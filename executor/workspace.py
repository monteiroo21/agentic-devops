import json
import time
from collections import Counter
from pydantic_ai import ModelRetry
from agent import run_agent_async
from catalogue import STATIC_CHECKS
from common import CONFIG, read_prompt
from executor.state import Part
from orchestrator import Orchestrator
from specialists import AGENTS, USAGE, PageWork, Run, page_args, page_parts, run_batch
from toolkits import element_id, same_page
from workflow import Questions

FLEET = CONFIG.fleet

def worker_report(task, part_id, run):
    return {"task": task["task"], "part": part_id, "agent": task["agent"], "page": task["page"],
            "skills": task["skills"], "status": run.status, "error": run.error, "lands_on": run.lands_on,
            "run": {"page": task["page"], **run.record()},
            "answers": {element_id(*pair): answer.model_dump() for pair, answer in run.answers.items()}}

class Workspace(Orchestrator):
    def __init__(self, args):
        super().__init__(args)
        self.work = {}  # by page id: the page's tools and what they collected

    def make_judges(self):
        return {}  # the agents replace the workflow's judges

    def worker_args(self, check, url, site_pages=()):
        return page_args(check, url, self.args.worker_backend, self.args.worker_model, self.args.no_think,
                         self.args.max_output_tokens, site_pages)

    def restore(self, state):
        self.pages = state.get("pages", {})
        self.page_ids = {page["url"]: page_id for page_id, page in self.pages.items()}
        crawl = state.get("crawl", {})
        self.crawl = {"started_at": crawl["started_at"]} if crawl else None
        self.crawl_s, self.crawl_reused = crawl.get("seconds"), crawl.get("reused", False)
        for record in state.get("static_runs", []) + state.get("reports", []):
            if record.get("lands_on"):
                self.lands_on[record["page"]] = record["lands_on"]

    def page_work(self, page_id):
        if page_id not in self.work:
            url = self.pages[page_id]["url"]
            site_pages = [self.pages[other]["url"] for other in self.to_analyze()]
            self.work[page_id] = PageWork(lambda check: self.worker_args(check, url, site_pages))
        return self.work[page_id]

    async def static_result(self, name, page_id):
        work = self.page_work(page_id)
        if STATIC_CHECKS[name].check == "links":
            if not await work.collect("links"):
                return {"status": "failed", "error": "the link checker couldn't read the page"}
            verdicts = Counter(link["check"]["verdict"] for link in work.analyzers["links"].links)
            return {"status": "checked", "links": dict(verdicts)}
        await work.collect("accessibility")  # says whether the page lands on another one, checked on its own
        if work.lands_on:
            self.lands_on[page_id] = work.lands_on
            return {"status": "lands on another page", "lands_on": work.lands_on}
        if not await work.collect_axe():
            return {"status": "failed", "error": "axe-core couldn't check the page"}
        axe = work.analyzers["accessibility"].axe
        return {"status": "checked",
                "violations": {rule["id"]: rule["impact"] for rule in axe["violations"]},
                "needs_review": sum(len(rule["nodes"]) for rule in axe["incomplete"])}

    def static_findings(self, name, page_id):
        static, work = STATIC_CHECKS[name], self.page_work(page_id)
        findings, _, _ = work.analyzers[static.check].workflow_report(Questions(None, None))
        return [finding for finding in findings
                if finding.source == static.source and getattr(finding, "verdict", None) is None]

    async def run_static_tool(self, entry):
        name, page_id = entry["check"], entry["page"]
        static, work, page_url = STATIC_CHECKS[name], self.page_work(page_id), self.pages[page_id]["url"]
        timing = {}

        async def call(url: str):
            if not same_page(url, page_url):
                raise ModelRetry(f"you were asked to check {page_url}: call {static.tool} with that URL")
            start = time.perf_counter()
            result = await self.static_result(name, page_id)
            timing["collect_s"] = time.perf_counter() - start
            print(f"=====Result of {static.tool}=====\n{json.dumps(result, ensure_ascii=False)}")
            return result

        call.__doc__ = (f"Runs the {name}, which {static.description} Its results go straight into the report.\n\n"
                        "Args:\n    url: The URL of the page you were asked to check.")
        prompt = read_prompt(FLEET.folder / "static-check.md", agent=static.agent, tool=static.tool)
        result, usage = await run_agent_async(work.analyzers["links"].args, prompt, f"Check the page {page_url}.", [],
                                              call, lambda result: [], None, output_name=static.tool,
                                              request_limit=FLEET.static_check_requests, raise_unavailable=True)
        result = result or {"status": "not called", "error": f"{static.agent} didn't call {static.tool}"}
        return {"check": name, "page": page_id, "agent": static.agent, "status": result["status"],
                "lands_on": result.get("lands_on"), "error": result.get("error"),
                "collect_s": round(timing.get("collect_s", 0.0), 1), "model_s": round(usage["model_s"], 1),
                **{key: usage[key] for key in USAGE}}

    async def recollect(self, state):
        for record in state.get("static_runs", []):
            if record["status"] == "checked":
                await self.static_result(record["check"], record["page"])

    async def toolkit(self, agent, page_id, skill_names):
        work = self.page_work(page_id)
        skills = [agent.skills[name] for name in skill_names]
        toolkit = agent.toolkit(work.for_part(), skills)
        first = [check for check in toolkit.checks if work.collected[check] is None]
        for check in toolkit.checks:
            await work.collect(check)
        return toolkit, skills, sum(work.collect_s[check] for check in first)

    async def split_task(self, task, items):
        agent, page_id = AGENTS[task["agent"]], task["page"]
        toolkit, _, collect_s = await self.toolkit(agent, page_id, task["skills"])
        url = self.pages[page_id]["url"]

        def ended(status, error=None, lands_on=None, known=0):
            run = Run(task["task"], agent.name, task["skills"], url, status=status, error=error, lands_on=lands_on,
                      known=known, collect_s=collect_s)
            return [], [worker_report(task, None, run)]

        unavailable = toolkit.unavailable()
        if unavailable:
            status, error, lands_on = unavailable
            if lands_on:
                self.lands_on[page_id] = lands_on
            return ended(status, error, lands_on)
        toolkit.prepare()
        for item_id, skill, shown, kept, alone in toolkit.asked:
            key = json.dumps([skill, shown, None if alone else url], sort_keys=True, ensure_ascii=False)
            element = {"page": url, "id": element_id(item_id, skill)}
            item = items.get(key)
            if item is None:
                items[key] = {"id": f"i{len(items) + 1}", "criterion": skill, "skill": skill, "shown": shown,
                              "kept": kept, "elements": [element], "owner": page_id,
                              "asked": [{"page": page_id, "element": element["id"]}]}
            elif item["owner"] == page_id:
                item["elements"].append(element)  # asked again, as the same page shows it twice
                item["asked"].append({"page": page_id, "element": element["id"]})
            else:
                item["elements"].append(element)
                toolkit.needs[item_id] = [need for need in toolkit.needs.get(item_id, []) if need != skill]
        ids = [item_id for item_id in toolkit.order if toolkit.needs.get(item_id)]
        if not ids:
            return ended("nothing new" if toolkit.total else "nothing to check", known=toolkit.total)
        known = toolkit.total - sum(len(toolkit.needs[item_id]) for item_id in ids)
        batches = page_parts(toolkit, ids)
        parts = [Part(**task, part=f"{task['task']}.{number}",
                      batch=f"{number} of {len(batches)}" if len(batches) > 1 else None,
                      needs={item_id: toolkit.needs[item_id] for item_id in batch},
                      known=known if number == 1 else 0, collect_s=round(collect_s, 1) if number == 1 else 0.0)
                 for number, batch in enumerate(batches, 1)]
        return parts, []

    async def run_part(self, part):
        agent = AGENTS[part["agent"]]
        toolkit, skills, _ = await self.toolkit(agent, part["page"], part["skills"])
        toolkit.prepare()  # the page's items, as split_task listed them
        toolkit.needs = {item_id: list(needs) for item_id, needs in part["needs"].items()}
        work = toolkit.work
        run = Run(part["task"], agent.name, part["skills"], work.url, batch=part["batch"], known=part["known"],
                  collect_s=part["collect_s"])
        print(f"\n====={agent.name} on {work.url}, task {part['task']}"
              + (f", part {part['batch']}" if part["batch"] else "") + f": {len(part['needs'])} item(s)=====")
        await run_batch(agent, work, skills, toolkit, run, list(part["needs"]))
        return worker_report(part, part["part"], run)
