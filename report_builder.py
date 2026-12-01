import time
from collections import Counter
from pydantic import BaseModel
from catalogue import STATIC_CHECKS, UNITS, names_to_units
from common import report_fields, report_path, without
from orchestrator import CHECKS, PageResult, SiteReport
from report_page import report_page
from specialists import AGENTS, USAGE, RatedVerdict
from tools.links import check_url
from workflow import Memory, Questions, page_report

RAN = ("checked", "nothing to check", "nothing new", "lands on another page")  # a run that needn't be repeated
# a link one skill failed isn't reported again by a later one, as when they ran one after the other on a page
LINK_SKILL_ORDER = ("soft-404", "redirect", "text-mismatch")

class LeftOut(BaseModel):
    name: str  # a static check, agent or skill
    pages: list[str]  # the ids of the pages, or ["all"] for every page with status 200 and HTML
    reason: str

class FleetReport(SiteReport):
    mode: str = "fleet"
    request: str  # what the user asked for
    thread_id: str  # the run's id in the checkpoints
    resumed: bool = False  # whether the run stopped and was resumed: its durations then only count the last process
    error: str | None = None  # why the run stopped early, like when the coordinator handed in no plan
    plan: dict | None  # the coordinator's ExecutionPlan
    worker_backend: str = "ollama"  # where the agents' model ran: ollama on this machine, or gemini in the cloud
    left_out: list[LeftOut]  # what the plan didn't run, with the coordinator's reasons
    agents: dict[str, list[str]]  # each agent's skills
    static_check_coverage: dict[str, dict[str, int]]  # per static check: its pages by how the run ended
    agent_coverage: dict[str, dict[str, dict[str, int]]]  # per agent and skill: its pages by how it ended, its items
    static_check_runs: list[dict]  # every run of a static check on a page, in order
    agent_runs: list[dict]  # every agent run on a page, in order: a task, or a part of one

def in_order(report):
    return int(report["task"][1:]), int(report["part"].split(".")[1]) if report["part"] else 0

def task_status(reports):
    statuses = {report["status"] for report in reports}
    if len(statuses) == 1:
        return statuses.pop()
    if not any(report["answers"] for report in reports):
        return "failed"
    return "partly answered"  # some parts were answered, and some weren't

def memory_of(state, reports):
    answers = {(report["page"], element): RatedVerdict.model_validate(answer)
               for report in reports for element, answer in report["answers"].items()}
    dropped = {(report["page"], element) for report in reports for element in report["dropped"]}
    memory = Memory()
    for key, item in state.get("items", {}).items():
        asked = [(entry["page"], entry["element"]) for entry in item["asked"]]
        if all(entry in dropped for entry in asked):
            continue
        answer = next((answers[entry] for entry in asked if entry in answers), None)
        memory.items[key] = {**without(item, "owner", "asked"), "answer": answer}
    return memory

class ReportBuilder:
    def __init__(self, state, context):
        self.state, self.context, self.workspace = state, context, context.workspace
        reports = sorted(state.get("reports", []), key=in_order)
        self.status = {}  # by (static check or skill, page id): how its run on that page ended
        for run in state.get("static_runs", []):
            self.status[(run["check"], run["page"])] = run["status"]
        by_task = {}
        for report in reports:
            by_task.setdefault(report["task"], []).append(report)
        for task_reports in by_task.values():
            for skill in task_reports[0]["skills"]:
                self.status[(skill, task_reports[0]["page"])] = task_status(task_reports)
        self.runs = [report["run"] for report in reports]
        self.workspace.memory = memory_of(state, reports)
        plan = state.get("plan")
        self.left_out = [LeftOut(name=entry["name"], pages=["all"], reason=entry["reason"])
                         for entry in plan["left_out"]] if plan else []

    def left_out_pairs(self):
        # by (static check or skill, page id): why the plan didn't run it there
        return {(unit, page_id): entry.reason for entry in self.left_out for unit in names_to_units(entry.name)
                for page_id in self.workspace.to_analyze()}

    def page_result(self, page_id, page, left_out):
        # per check, whether all, some or none of its static checks and skills ran on the page, and why not
        checks, why = {}, {}
        for check in CHECKS:
            if check == "accessibility" and page_id in self.workspace.lands_on:
                checks[check], why[check] = "lands on another page", self.workspace.lands_on[page_id]
                continue
            names = [unit for unit, unit_check in UNITS.items() if unit_check == check]
            ran = [name for name in names if self.status.get((name, page_id)) in RAN]
            partly = [name for name in names if self.status.get((name, page_id)) == "partly answered"]
            failed = [name for name in names if self.status.get((name, page_id)) == "failed"]
            reasons = {}
            for name in names:
                if name not in ran and (name, page_id) in left_out:
                    reasons.setdefault(left_out[(name, page_id)], []).append(name)
            if len(ran) == len(names):
                checks[check] = "analyzed"
            elif ran or partly:
                checks[check] = "partly analyzed"
            elif failed:
                checks[check] = "failed"
            elif reasons:
                checks[check] = "left out"
            else:
                checks[check] = "not analyzed"
            notes = [f"{', '.join(partly)} left some items unanswered"] if partly else []
            notes += [f"{', '.join(failed)} failed"] if failed else []
            notes += [reason if len(left) == len(names) else f"{', '.join(left)} left out: {reason}"
                      for reason, left in reasons.items()]
            if notes:
                why[check] = "; ".join(notes)
        return PageResult(id=page_id, url=page["url"], status=page["status"], content_type=page["content_type"],
                          checks=checks, why=why)

    def page_reports(self):
        # each page's static findings, as the workflow reports them: the link checker's, and axe-core's violations. They
        # only count on the pages their static check ran on: elsewhere, the tools only ran for an agent
        context = self.context
        for page_id, work in self.workspace.work.items():
            for check, analyzer in work.analyzers.items():
                if work.collected[check]:
                    report = page_report(analyzer, Questions(None, None), Counter(), 0, Counter(), context.started_at,
                                         context.start)
                    not_run = {static.source for name, static in STATIC_CHECKS.items()
                               if static.check == check and self.status.get((name, page_id)) != "checked"}
                    report.findings = [finding for finding in report.findings if finding.source not in not_run]
                    self.workspace.reports[check][page_id] = report
                elif work.collected[check] is False and not (check == "accessibility" and work.lands_on):
                    self.workspace.errors[check][page_id] = "the tools couldn't read the page"

    def item_findings(self):
        # a link that soft-404 failed isn't also reported as a redirect or a text mismatch, nor one that redirect failed
        # as a text mismatch. Every verdict stays in the items
        findings = self.workspace.item_findings()
        skill_of = {item["id"]: item["criterion"] for item in self.workspace.memory.items.values()}
        failed = {skill: {finding.url for finding in findings
                          if skill_of.get(finding.item) == skill and finding.verdict == "fail"}
                  for skill in LINK_SKILL_ORDER}

        def reported_before(finding):
            skill = skill_of.get(finding.item)
            if skill not in LINK_SKILL_ORDER[1:]:
                return False
            if check_url(finding.url)["final_url"] in failed["soft-404"]:
                return True
            return skill == "text-mismatch" and finding.url in failed["redirect"]
        return [finding for finding in findings if not reported_before(finding)]

    def site_report(self):
        state, context, workspace = self.state, self.context, self.workspace
        args, usage = context.args, Counter(state.get("plan_usage", {}))
        static_runs = state.get("static_runs", [])
        self.page_reports()
        left_out = self.left_out_pairs()
        items = list(workspace.memory.items.values())
        findings = workspace.fact_findings() + self.item_findings()
        totals, by_worker = Counter(), {}
        for run in self.runs:
            used = {key: run[key] for key in (*USAGE, "model_s", "collect_s")}
            totals.update(used)
            by_worker.setdefault(run["agent"], Counter()).update(used)
        for run in static_runs:
            totals["collect_s"] += run["collect_s"]
            by_worker.setdefault(run["check"], Counter())["collect_s"] += run["collect_s"]
        coverage = {
            "pages": {"found": len(workspace.pages), "to_analyze": len(workspace.to_analyze())},
            "items": {"elements_judged": sum(len(item["elements"]) for item in items)},  # across pages
        }

        def pages_by_status(name, statuses):
            counts = {f"pages_{status.replace(' ', '_')}": sum(self.status.get((name, page_id)) == status
                                                                for page_id in workspace.to_analyze())
                      for status in statuses}
            counts["pages_left_out"] = sum((name, page_id) in left_out and (name, page_id) not in self.status
                                           for page_id in workspace.to_analyze())
            return counts

        static_check_coverage = {name: pages_by_status(name, ("checked", "lands on another page", "failed"))
                                 for name in STATIC_CHECKS}
        agent_coverage = {agent.name: {skill: {
            **pages_by_status(skill, (*RAN, "partly answered", "failed")),
            "items": sum(item["criterion"] == skill for item in items),
            "items_unanswered": sum(item["criterion"] == skill and item["answer"] is None for item in items),
        } for skill in agent.skills} for agent in AGENTS.values()}
        # everything but the coordinator's model: the crawl, the static checks and the agents
        tools_s = round(time.perf_counter() - context.start - usage["model_s"], 1)
        return FleetReport(
            **report_fields(context.lead, context.started_at, context.start, usage),
            counts=dict(Counter(finding.severity for finding in findings)),
            narrative=None,  # the coordinator doesn't see the results, so it writes no summary of them
            rejected_submissions=usage["rejected_submissions"],
            unbacked_claims=usage["unbacked_claims"],
            text_replies=usage["text_replies"],
            request=state["request"],
            thread_id=context.thread_id,
            resumed=context.resumed,
            error=state.get("error"),
            plan=state.get("plan"),
            worker_backend=args.worker_backend,
            left_out=self.left_out,
            agents={agent.name: list(agent.skills) for agent in AGENTS.values()},
            worker_model=args.worker_model,
            worker_thinking=not args.no_think,
            worker_llm_requests=totals["llm_requests"],
            worker_input_tokens=totals["input_tokens"],
            worker_output_tokens=totals["output_tokens"],
            worker_truncated_replies=totals["truncated_replies"],
            worker_invalid_replies=totals["text_replies"],  # replies with no tool call
            worker_model_s=round(totals["model_s"], 1),
            worker_collect_s=round(totals["collect_s"], 1),
            worker_by_check={name: {key: round(value, 1) for key, value in used.items()}
                             for name, used in by_worker.items()},
            tools_s=tools_s,
            crawl_s=workspace.crawl_s,
            crawl_started_at=workspace.crawl["started_at"] if workspace.crawl else None,
            crawl_reused=workspace.crawl_reused,
            coverage=coverage,
            static_check_coverage=static_check_coverage,
            agent_coverage=agent_coverage,
            decisions={},
            rounds=[],
            refused_decisions=[],
            pages=[self.page_result(page_id, page, left_out) for page_id, page in workspace.pages.items()],
            findings=findings,
            items=workspace.item_results(),
            static_check_runs=static_runs,
            agent_runs=self.runs,
        )

def write_report(state, context):
    report = ReportBuilder(state, context).site_report()
    path = report_path("fleet", context.lead)
    path.write_text(report.model_dump_json(indent=2))
    page = path.with_suffix(".html")
    page.write_text(report_page(report.model_dump(mode="json")))
    print(f"=====Report saved to {path}, and as a page to {page}=====")
    return path
