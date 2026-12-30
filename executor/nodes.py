import asyncio
import json
import time
from pathlib import Path
from typing import Literal
from langgraph.runtime import Runtime
from langgraph.types import Command, Send
from pydantic import ValidationError
from catalogue import STATIC_CHECKS
from coordinator import (SitePlan, plan_from_brief, plan_from_site, plan_path, plan_summary, run_command, save_config,
                         save_plan, skills_for, unknown_names)
from crawl import crawl_path
from executor.context import Context
from executor.state import Part, State, StaticCall, StaticTask, Task
from report_agent import run_report_agent
from report_builder import save_report, write_report
from result import first_fail
from site_file import SiteFile

def stop(error, **update):
    return Command(update={"error": error, **update}, goto="build_report")

async def run_crawler(state: State, runtime: Runtime[Context]):
    workspace = runtime.context.workspace
    if state.get("plan"):
        print(f"\n=====Using the plan of {runtime.context.args.plan_from} and its crawl, of "
              f"{state['crawl']['started_at']}: what the site got since then isn't in it=====")
        return {}
    print("\n=====Crawling the site=====")
    await asyncio.to_thread(workspace.crawl_site_tool)
    return {"pages": workspace.pages, "crawl": {"started_at": workspace.crawl["started_at"],
                                                "file": crawl_path(workspace.crawl).name,
                                                "reused": workspace.crawl_reused, "seconds": workspace.crawl_s}}

async def build_plan(state: State, runtime: Runtime[Context]) -> Command[Literal["start_turn", "build_report"]]:
    workspace, args, lead = runtime.context.workspace, runtime.context.args, runtime.context.lead
    if not workspace.to_analyze():
        return stop("the crawl found no page to check")
    if state.get("plan"):
        return saved_plan(state, args, workspace.pages)
    if state.get("brief"):
        answer, problems, usage = await plan_from_brief(state["brief"], workspace, lead)
        site, plan = (answer.config, answer.plan) if answer else (None, None)
    else:
        site = SiteFile.model_validate(state["site"])
        plan, problems, usage = await plan_from_site(site, workspace, lead)
    update = {"plan_usage": dict(usage)}
    if plan is None:
        return stop("the orchestrator handed in no plan", **update)
    if state.get("brief"):
        save_config(args.site, site, state["brief"]["path"])
        print(f"\n=====The orchestrator's configuration, saved in {args.site}=====\n{Path(args.site).read_text()}")
        update["site"] = site.model_dump()
        workspace.use_site(update["site"])
    path = plan_path(args.site)
    save_plan(path, plan, state["crawl"]["file"], args.site)
    again = run_command(args.site, path)
    if problems:
        return stop(f"the orchestrator didn't fix what was wrong in its answer: {'; '.join(problems)}. It is saved in "
                    f"{args.site} and {path}: fix it there, then run  {again}", **update)
    print(f"\n=====The orchestrator's plan, saved in {path}=====\n{plan_summary(plan, workspace.pages)}\n"
          f"To run it again, as it is or once you have edited it:  {again}")
    return Command(update={"plan": plan.model_dump(), **update}, goto="start_turn")

def saved_plan(state, args, pages):
    # --plan-from: the plan of an earlier run
    try:
        plan = SitePlan.model_validate(state["plan"])
        problems = unknown_names(plan, SiteFile.model_validate(state["site"]), pages)
    except ValidationError:
        problems = ["it was made by an older version of the orchestrator"]
    if problems:
        return Command(update={"plan": None, "error": f"the plan of {args.plan_from} can't be followed: "
                                                      + "; ".join(problems)}, goto="build_report")
    print(f"\n=====The plan of {args.plan_from}=====\n{plan_summary(plan, pages)}")
    return Command(goto="start_turn")

async def start_turn(state: State) -> Command[Literal["call_static_tool", "split_into_parts", "build_report"]]:
    hand_offs, turn, checks = state["plan"]["hand_offs"], state.get("turn", 0), state["site"]["checks"]
    while turn < len(hand_offs) and not hand_offs[turn]["pages"]:
        turn += 1
    if state.get("stopped") or turn >= len(hand_offs):
        return Command(goto="build_report")
    agent, pages = hand_offs[turn]["agent"], list(dict.fromkeys(hand_offs[turn]["pages"]))
    first, skills = len(state.get("tasks", [])), skills_for(agent, checks)
    tasks = [Task(task=f"t{first + number}", agent=agent, page=page_id, skills=skills)
             for number, page_id in enumerate(pages, 1)]
    static_tasks = [StaticTask(check=name, page=page_id) for page_id in pages
                    for name, static in STATIC_CHECKS.items() if static.agent == agent and static.check in checks]
    print(f"\n=====Turn {turn + 1} of {len(hand_offs)}: {agent}, on {len(pages)} pages=====")
    calls = [Send("call_static_tool", StaticCall(**entry, site=state["site"], plan=state["plan"]))
             for entry in static_tasks]
    return Command(update={"turn": turn, "tasks": tasks, "static_tasks": static_tasks},
                   goto=calls or "split_into_parts")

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
        failing = first_fail(workspace.static_findings(entry["check"], entry["page"]), static.check, site, plan,
                             entry["page"])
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
    # this turn's tasks, the last ones; the items of earlier turns are kept, so item ids go on from theirs
    workspace, hand_off = runtime.context.workspace, state["plan"]["hand_offs"][state["turn"]]
    items, parts, reports = dict(state.get("items", {})), [], []
    tasks = state["tasks"][-len(set(hand_off["pages"])):]
    for task in tasks:
        task_parts, task_reports = await workspace.split_task(task, items)
        parts += task_parts
        reports += task_reports
    new = len(items) - len(state.get("items", {}))
    print(f"\n====={hand_off['agent']}: {len(tasks)} tasks in {len(parts)} parts, {new} distinct items=====")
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

async def write_summary(state: State, runtime: Runtime[Context]):
    path = Path(state["report_path"])
    report = json.loads(path.read_text())
    if report.get("report_agent"):
        return {}
    start = time.perf_counter()
    written = await run_report_agent(report, runtime.context.workspace.worker_args("links", report["target"]))
    if written is None:
        return {}
    summary, causes, record = written
    seconds = round(time.perf_counter() - start, 1)
    report.update(narrative=summary, causes=causes, report_agent={**record, "seconds": seconds},
                  duration_s=round(report["duration_s"] + seconds, 1), tools_s=round(report["tools_s"] + seconds, 1))
    if summary:
        print(f"\n=====The report agent's summary=====\n{summary}")
    for cause in causes:
        print(f"- {cause['cause']} ({', '.join(cause['problems'])})")
    save_report(path, report)
    return {}
