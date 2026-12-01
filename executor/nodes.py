import asyncio
from typing import Literal
from langgraph.runtime import Runtime
from langgraph.types import Command, Send
from coordinator import plan_checks
from executor.context import Context
from executor.state import Part, State, Task
from report_builder import write_report
from specialists import AGENTS

async def build_plan(state: State, runtime: Runtime[Context]) -> Command[Literal["run_crawler", "build_report"]]:
    plan, usage = await plan_checks(state["request"], runtime.context.lead)
    if plan is None:
        return Command(update={"error": "the coordinator handed in no plan", "plan_usage": dict(usage)},
                       goto="build_report")
    print(f"\n=====The coordinator's plan=====\n{plan.model_dump_json(indent=2)}")
    return Command(update={"plan": plan.model_dump(), "plan_usage": dict(usage)}, goto="run_crawler")

async def run_crawler(state: State, runtime: Runtime[Context]):
    workspace = runtime.context.workspace
    print("\n=====Crawling the site=====")
    await asyncio.to_thread(workspace.crawl_site_tool)
    return {"pages": workspace.pages, "crawl": {"started_at": workspace.crawl["started_at"],
                                                "reused": workspace.crawl_reused, "seconds": workspace.crawl_s}}

async def decompose_plan(state: State, runtime: Runtime[Context]):
    plan, pages = state["plan"], runtime.context.workspace.to_analyze()
    static_tasks = [{"check": check, "page": page_id} for check in plan["static_checks"] for page_id in pages]
    tasks = []
    for page_id in pages:
        for entry in plan["agents"]:
            tasks.append(Task(task=f"t{len(tasks) + 1}", agent=entry["agent"], page=page_id,
                              skills=entry["skills"] or list(AGENTS[entry["agent"]].skills)))
    return {"static_tasks": static_tasks, "tasks": tasks}

async def run_deterministic_tools(state: State, runtime: Runtime[Context]):
    workspace, runs = runtime.context.workspace, []
    for entry in state["static_tasks"]:
        print(f"\n=====Static check {entry['check']} on {entry['page']}=====")
        runs.append(await workspace.run_static_check(entry["check"], entry["page"]))
    return {"static_runs": runs}

async def split_into_parts(state: State, runtime: Runtime[Context]):
    workspace, items, parts, reports = runtime.context.workspace, {}, [], []
    for task in state["tasks"]:
        task_parts, task_reports = await workspace.split_task(task, items)
        parts += task_parts
        reports += task_reports
    print(f"\n====={len(state['tasks'])} tasks in {len(parts)} parts, {len(items)} distinct items=====")
    return {"items": items, "parts": parts, "reports": reports}

def fan_out(state: State):
    if not state.get("parts"):
        return "build_report"
    return [Send("run_sub_agent", part) for part in state["parts"]]

async def run_sub_agent(part: Part, runtime: Runtime[Context]):
    async with runtime.context.slots:
        report = await runtime.context.workspace.run_part(part)
    return {"reports": [report]}

async def build_report(state: State, runtime: Runtime[Context]):
    await runtime.context.workspace.recollect(state)
    return {"report_path": str(write_report(state, runtime.context))}
