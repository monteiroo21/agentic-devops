import asyncio
from typing import Literal
from langgraph.runtime import Runtime
from langgraph.types import Command, Send
from pydantic import ValidationError
from catalogue import STATIC_CHECKS
from coordinator import SitePlan, plan_problems, plan_site, plan_summary, skills_for
from executor.context import Context
from executor.state import Part, State, StaticCall, StaticTask, Task
from report_builder import write_report
from result import first_fail
from site_file import SiteFile

async def run_crawler(state: State, runtime: Runtime[Context]):
    workspace = runtime.context.workspace
    if state.get("plan"):
        print(f"\n=====Using the crawl and the plan of {runtime.context.args.plan_from}=====")
        return {}
    print("\n=====Crawling the site=====")
    await asyncio.to_thread(workspace.crawl_site_tool)
    return {"pages": workspace.pages, "crawl": {"started_at": workspace.crawl["started_at"],
                                                "reused": workspace.crawl_reused, "seconds": workspace.crawl_s}}

async def build_plan(state: State, runtime: Runtime[Context]) -> Command[Literal["decompose_plan", "build_report"]]:
    workspace = runtime.context.workspace
    if not workspace.to_analyze():
        return Command(update={"error": "the crawl found no page to check"}, goto="build_report")
    site = SiteFile.model_validate(state["site"])
    if state.get("plan"):  # --plan-from: an earlier run's plan, made on the same crawl
        earlier = runtime.context.args.plan_from
        try:
            plan = SitePlan.model_validate(state["plan"])
            problems = plan_problems(plan, site, workspace.to_analyze())
        except ValidationError:
            plan, problems = None, ["it was made by an older version of the orchestrator"]
        if problems:
            return Command(update={"error": f"the plan of {earlier} doesn't fit the site file, so make a new one: "
                                            + "; ".join(problems)}, goto="build_report")
        print(f"\n=====The plan of {earlier}=====\n{plan_summary(plan, workspace.pages)}")
        return Command(goto="decompose_plan")
    plan, usage = await plan_site(site, workspace, runtime.context.lead)
    if plan is None:
        return Command(update={"error": "the orchestrator handed in no plan", "plan_usage": dict(usage)},
                       goto="build_report")
    print(f"\n=====The orchestrator's plan=====\n{plan_summary(plan, workspace.pages)}")
    return Command(update={"plan": plan.model_dump(), "plan_usage": dict(usage)}, goto="decompose_plan")

async def decompose_plan(state: State, runtime: Runtime[Context]):
    plan, checks = state["plan"], state["site"]["checks"]
    pages, tasks, planned = [], [], set()
    for turn in plan["agent_order"]:
        agent, skills = turn["agent"], skills_for(turn["agent"], checks)
        for area in plan["areas"] if skills else []:
            for page_id in area["check"] if agent in area["sub_agents"] else []:
                if page_id not in pages:
                    pages.append(page_id)
                if (agent, page_id) not in planned:
                    planned.add((agent, page_id))
                    tasks.append(Task(task=f"t{len(tasks) + 1}", agent=agent, page=page_id, skills=skills))
    turns = list(dict.fromkeys(task["agent"] for task in tasks))
    static_tasks = [StaticTask(check=name, page=task["page"]) for task in tasks
                    for name, static in STATIC_CHECKS.items() if static.agent == task["agent"] and static.check in checks]
    print(f"\n====={len(tasks)} agent tasks and {len(static_tasks)} static checks on {len(pages)} pages, in "
          f"{len(turns)} turns: {', '.join(turns)}=====")
    return {"static_tasks": static_tasks, "tasks": tasks, "turns": turns, "turn": 0}

async def start_turn(state: State) -> Command[Literal["call_static_tool", "split_into_parts", "build_report"]]:
    turns, turn = state["turns"], state["turn"]
    if state.get("stopped") or turn >= len(turns):
        return Command(goto="build_report")
    agent = turns[turn]
    print(f"\n=====Turn {turn + 1} of {len(turns)}: {agent}=====")
    calls = [Send("call_static_tool", StaticCall(**entry, site=state["site"], plan=state["plan"]))
             for entry in state["static_tasks"] if STATIC_CHECKS[entry["check"]].agent == agent]
    return Command(goto=calls or "split_into_parts")

async def call_static_tool(call: StaticCall, runtime: Runtime[Context]):
    workspace, site, plan = runtime.context.workspace, call["site"], call["plan"]
    entry = StaticTask(check=call["check"], page=call["page"])
    async with runtime.context.slots:
        if workspace.stopped:
            return {}  # an earlier tool found a problem that fails the run, so this one isn't called
        static, url = STATIC_CHECKS[entry["check"]], workspace.pages[entry["page"]]["url"]
        print(f"\n====={static.agent} calls {static.tool} on {url}=====")
        run = await workspace.run_static_tool(entry, site, plan)
        if not site["result"]["stop_at_first_fail"] or run["status"] != "checked" or workspace.stopped:
            return {"static_runs": [run]}
        failing = first_fail(workspace.static_findings(entry["check"], entry["page"]), site, plan, entry["page"])
        if not failing:
            return {"static_runs": [run]}
        why = (f"{entry['check']} found {failing.rule}" + (f" ({failing.impact})" if failing.impact else "")
               + f" on {url}, which matches a fail_when rule")
        print(f"\n=====Stopping at the first fail: {why}=====")
        workspace.stopped = why  # the turn's other tool runs, waiting for the slot, see it and aren't called
        return {"static_runs": [run], "stopped": why}

async def after_static_tools(state: State) -> Command[Literal["split_into_parts", "build_report"]]:
    return Command(goto="build_report" if state.get("stopped") else "split_into_parts")

async def split_into_parts(state: State, runtime: Runtime[Context]):
    # the current agent's tasks; the items of earlier turns are kept, so item ids go on from theirs
    workspace, agent = runtime.context.workspace, state["turns"][state["turn"]]
    items, parts, reports = dict(state.get("items", {})), [], []
    tasks = [task for task in state["tasks"] if task["agent"] == agent]
    for task in tasks:
        task_parts, task_reports = await workspace.split_task(task, items)
        parts += task_parts
        reports += task_reports
    new = len(items) - len(state.get("items", {}))
    print(f"\n====={agent}: {len(tasks)} tasks in {len(parts)} parts, {new} distinct items=====")
    return {"items": items, "parts": parts, "reports": reports}

def fan_out(state: State):
    if not state.get("parts"):
        return "end_turn"
    return [Send("run_sub_agent", part) for part in state["parts"]]

async def run_sub_agent(part: Part, runtime: Runtime[Context]):
    async with runtime.context.slots:
        report = await runtime.context.workspace.run_part(part)
    return {"reports": [report]}

async def end_turn(state: State):
    return {"turn": state["turn"] + 1}

async def build_report(state: State, runtime: Runtime[Context]):
    await runtime.context.workspace.recollect(state)
    return {"report_path": str(write_report(state, runtime.context))}
