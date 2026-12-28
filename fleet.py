import argparse
import asyncio
import time
from argparse import Namespace
from datetime import datetime, timezone
from langfuse import propagate_attributes
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from agent import ModelUnavailable
from common import CONFIG, start_tracing
from executor.context import Context
from executor.graph import RECURSION_LIMIT, build_graph
from executor.workspace import Workspace
from site_file import Accessibility, SiteFileError, load_site
from specialists import BACKENDS, agent_model
from tools.links import remember_results

FLEET = CONFIG.fleet

def parse_args():
    parser = argparse.ArgumentParser(description="Check a website with a fleet: a Gemini model reads the site file "
                                                 "and the crawled pages, divides the site into areas, decides which "
                                                 "areas matter to each persona, and which agents check which pages. "
                                                 "The agents are models that each own a few related skills, small "
                                                 "local ones by default, and their findings are final.")
    parser.add_argument("--site", help="the site file: the site's URL and description, what to check, and the "
                                       "personas who use it, like sites/veloribeira.yaml")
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
    parser.add_argument("--plan-from", metavar="THREAD_ID",
                        help="use again the crawl and the plan of an earlier run, by the thread id it printed, "
                             "instead of crawling the site and asking the orchestrator")
    parser.add_argument("--recrawl", action="store_true",
                        help="crawl the site again, even if a recent crawl of it was saved")
    parser.add_argument("--max-pages", type=int, default=CONFIG.crawl.max_pages,
                        help=f"the most pages the crawl requests, nearest the start page first "
                             f"(default {CONFIG.crawl.max_pages})")
    parser.add_argument("--resume", metavar="THREAD_ID",
                        help="go on with a run that stopped, by the thread id it printed, with that run's options")
    args = parser.parse_args()
    if args.resume:
        return args, None
    if not args.site:
        parser.error("give the site file with --site, or --resume a run that stopped")
    try:
        site = load_site(args.site)
    except SiteFileError as error:
        parser.error(str(error))
    args.url = site.site.url
    if args.plan_from and args.recrawl:
        parser.error("--plan-from uses the earlier run's crawl, so it can't go with --recrawl")
    if args.max_pages < 1:
        parser.error("--max-pages must be at least 1")
    args.worker_model = agent_model(parser, args.worker_backend, args.worker_model, args.no_think,
                                    args.max_output_tokens)
    return args, site

def resume_hint(thread_id):
    return f"=====The parts that finished are saved: go on with  uv run fleet.py --resume {thread_id}====="

async def run(args, site, thread_id):
    FLEET.checkpoints.parent.mkdir(parents=True, exist_ok=True)
    async with AsyncSqliteSaver.from_conn_string(str(FLEET.checkpoints)) as checkpointer:
        graph = build_graph(checkpointer)
        config = {"configurable": {"thread_id": thread_id}, "recursion_limit": RECURSION_LIMIT}
        inputs, saved = {"run": vars(args), "site": site.model_dump() if site else None}, None
        if args.resume:
            snapshot = await graph.aget_state(config)
            if not snapshot.values:
                raise SystemExit(f"There is no run {thread_id} in {FLEET.checkpoints}")
            if not snapshot.next:
                raise SystemExit(f"The run {thread_id} has finished: its report is {snapshot.values.get('report_path')}")
            args, inputs, saved = Namespace(**snapshot.values["run"]), None, snapshot.values
            print(f"=====Resuming {thread_id}, at {', '.join(snapshot.next)}=====")
        elif args.plan_from:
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
        if saved is not None:
            context.workspace.restore(saved)
        elif args.plan_from:
            context.workspace.restore(inputs)  # the earlier run's pages
        levels = (saved or inputs)["site"].get("accessibility")
        if levels:
            context.workspace.axe_tags = Accessibility.model_validate(levels).run_tags()
        try:
            with propagate_attributes(session_id=thread_id):
                await graph.ainvoke(inputs, config, context=context, durability="sync")
        except ModelUnavailable as error:
            print(f"\n=====The run stopped, as the agents' model can't be used: {error}=====\n{resume_hint(thread_id)}")
            return
    print(f"=====Checkpoints saved in {FLEET.checkpoints}, as thread {thread_id}=====")

def main():
    start_tracing()
    args, site = parse_args()
    remember_results()  # each URL is checked once, however many pages link to it
    thread_id = args.resume or f"fleet-{datetime.now():%Y%m%d-%H%M%S}"
    try:
        asyncio.run(run(args, site, thread_id))
    except KeyboardInterrupt:
        print(f"\n=====Stopped=====\n{resume_hint(thread_id)}")

if __name__ == "__main__":
    main()
