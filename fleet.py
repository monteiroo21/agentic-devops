import argparse
import asyncio
import time
from argparse import Namespace
from datetime import datetime, timezone
from pathlib import Path
from langfuse import propagate_attributes
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from agent import ModelUnavailable
from common import CONFIG, start_tracing
from coordinator import config_path, load_plan, plan_path, run_command
from executor.context import Context
from executor.graph import RECURSION_LIMIT, build_graph
from executor.workspace import Workspace
from site_file import SiteFileError, load_brief, load_site
from specialists import BACKENDS, agent_model
from tools.links import remember_results

FLEET = CONFIG.fleet

def inputs_from(args):
    if args.brief:
        brief = load_brief(args.brief)
        args.site, args.url = config_path(args.brief), brief["header"]["url"]
        refuse_to_overwrite(args, [args.site, plan_path(args.site)])
        return {"brief": brief}
    site = load_site(args.site)
    args.url = site.site.url
    if not args.plan_from:
        refuse_to_overwrite(args, [plan_path(args.site)])
    reused = load_plan(args.plan_from) if args.plan_from and args.plan_from.endswith(".yaml") else {}
    return {"site": site.model_dump(), **reused}

def refuse_to_overwrite(args, paths):
    there, plan = [path for path in paths if Path(path).exists()], plan_path(args.site)
    if not there or args.overwrite:
        return
    again = ""
    if Path(args.site).exists():
        again = f"To use what is there, run  {run_command(args.site, plan if plan in there else None)}\n"
    raise SiteFileError(f"an earlier run saved {' and '.join(there)}, which may have been edited since.\n{again}"
                        "To replace what is there, add --overwrite")

def parse_args():
    parser = argparse.ArgumentParser(description="Check a website with a fleet: a Gemini model reads the site's brief "
                                                 "or site file and the crawled pages, writes what each persona comes "
                                                 "to do, page by page, decides which areas of the site matter to "
                                                 "them, and which agents check which pages. It saves that plan as a "
                                                 "file, to edit and to run again. The agents are models that each own "
                                                 "a few related skills, small local ones by default, and their "
                                                 "findings are final.")
    parser.add_argument("--brief", metavar="FILE.md",
                        help="the site's brief: a header with its url and the WCAG level it must meet, and then the "
                             "site and its personas in plain words, like sites/veloribeira.md. The orchestrator "
                             "reads it with the crawled pages, and writes the site file, with what fails a run, and "
                             "the plan next to it")
    parser.add_argument("--site", metavar="FILE.yaml",
                        help="the site file: the site's URL and description, what to check, and the personas who use "
                             "it, like sites/veloribeira.config.yaml, which a run with --brief writes")
    parser.add_argument("--model", help=f"the coordinator's Gemini model (default {CONFIG.models.gemini})")
    parser.add_argument("--worker-backend", choices=BACKENDS, default="ollama",
                        help="where the agents' model runs: ollama (a local model, the default) or gemini (Google's "
                             "API, in the cloud)")
    parser.add_argument("--worker-model", help="the agents' model; defaults to "
                                               + ", ".join(f"{model} for {backend}"
                                                           for backend, model in CONFIG.models.model_dump().items()))
    parser.add_argument("--no-think", action="store_true",
                        help="ollama only: the agents answer without thinking first, which is much faster on a CPU")
    parser.add_argument("--max-output-tokens", type=int, default=FLEET.max_output_tokens,
                        help="ollama only: the most tokens an agent may write per turn, thinking included "
                             f"(default {FLEET.max_output_tokens})")
    parser.add_argument("--plan-from", metavar="PLAN",
                        help="with --site: use again the plan of an earlier run and its crawl, instead of crawling the "
                             "site and asking the orchestrator. The plan's file, like sites/veloribeira.plan.yaml, "
                             "with what was edited in it, or the thread id the run printed")
    parser.add_argument("--overwrite", action="store_true",
                        help="write the plan anew over the file an earlier run saved, and with --brief the site file "
                             "too")
    parser.add_argument("--recrawl", action="store_true",
                        help="crawl the site again, even if a recent crawl of it was saved")
    parser.add_argument("--max-pages", type=int, default=CONFIG.crawl.max_pages,
                        help=f"the most pages the crawl requests, nearest the start page first "
                             f"(default {CONFIG.crawl.max_pages})")
    parser.add_argument("--resume", metavar="THREAD_ID",
                        help="go on with a run that stopped, by the thread id it printed, with that run's options")
    args = parser.parse_args()
    if args.resume:
        return args, {}
    if bool(args.brief) == bool(args.site):
        parser.error("give the site's brief with --brief or its site file with --site, or --resume a run that stopped")
    if args.plan_from and args.brief:
        parser.error("--plan-from goes with --site, the site file the plan was made for: a brief makes a new one")
    if args.plan_from and args.recrawl:
        parser.error("--plan-from uses the earlier run's crawl, so it can't go with --recrawl")
    if args.plan_from and args.overwrite:
        parser.error("--plan-from uses the plan as it is, so there is nothing to --overwrite")
    if args.max_pages < 1:
        parser.error("--max-pages must be at least 1")
    args.worker_model = agent_model(parser, args.worker_backend, args.worker_model, args.no_think,
                                    args.max_output_tokens)
    try:
        inputs = inputs_from(args)
    except SiteFileError as error:
        parser.error(str(error))
    return args, inputs

def resume_hint(thread_id):
    return f"=====The parts that finished are saved: go on with  uv run fleet.py --resume {thread_id}====="

async def run(args, inputs, thread_id):
    FLEET.checkpoints.parent.mkdir(parents=True, exist_ok=True)
    async with AsyncSqliteSaver.from_conn_string(str(FLEET.checkpoints)) as checkpointer:
        graph = build_graph(checkpointer)
        config = {"configurable": {"thread_id": thread_id}, "recursion_limit": RECURSION_LIMIT}
        inputs, saved = {"run": vars(args), **inputs}, None
        if args.resume:
            snapshot = await graph.aget_state(config)
            if not snapshot.values:
                raise SystemExit(f"There is no run {thread_id} in {FLEET.checkpoints}")
            if not snapshot.next:
                raise SystemExit(f"The run {thread_id} has finished: its report is {snapshot.values.get('report_path')}")
            args, inputs, saved = Namespace(**snapshot.values["run"]), None, snapshot.values
            print(f"=====Resuming {thread_id}, at {', '.join(snapshot.next)}=====")
        elif args.plan_from and "plan" not in inputs:  # a thread id
            earlier = (await graph.aget_state({"configurable": {"thread_id": args.plan_from}})).values
            if not earlier.get("plan"):
                raise SystemExit(f"The run {args.plan_from} has no plan to use again"
                                 + (f": {earlier['error']}" if earlier.get("error") else ""))
            inputs.update(plan=earlier["plan"], pages=earlier["pages"],
                          crawl={**earlier["crawl"], "reused": True, "seconds": 0.0})
        lead = Namespace(url=args.url, backend="gemini", model=args.model, no_think=False,
                         max_output_tokens=CONFIG.ollama.max_output_tokens)
        context = Context(args=args, lead=lead, workspace=Workspace(args),
                          slots=asyncio.Semaphore(FLEET.parallel_tasks), thread_id=thread_id,
                          started_at=datetime.now(timezone.utc).isoformat(), start=time.perf_counter(),
                          resumed=saved is not None)
        context.workspace.restore(saved or inputs)
        try:
            with propagate_attributes(session_id=thread_id):
                await graph.ainvoke(inputs, config, context=context, durability="sync")
        except ModelUnavailable as error:
            print(f"\n=====The run stopped, as the agents' model can't be used: {error}=====\n{resume_hint(thread_id)}")
            return
    print(f"=====Checkpoints saved in {FLEET.checkpoints}, as thread {thread_id}=====")

def main():
    start_tracing()
    args, inputs = parse_args()
    remember_results()  # each URL is checked once, however many pages link to it
    thread_id = args.resume or f"fleet-{datetime.now():%Y%m%d-%H%M%S}"
    try:
        asyncio.run(run(args, inputs, thread_id))
    except KeyboardInterrupt:
        print(f"\n=====Stopped=====\n{resume_hint(thread_id)}")

if __name__ == "__main__":
    main()
