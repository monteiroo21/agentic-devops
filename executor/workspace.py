from catalogue import STATIC_CHECKS
from orchestrator import Orchestrator
from specialists import AGENTS, PageWork, page_args, run_task, task_status

class Workspace(Orchestrator):
    def __init__(self, args):
        super().__init__(args)
        self.work = {}  # by page id: the page's tools, items and answers

    def make_judges(self):
        return {}  # the agents replace the workflow's judges

    def worker_args(self, check, url, site_pages=()):
        return page_args(check, url, self.args.worker_backend, self.args.worker_model, self.args.no_think,
                         self.args.max_output_tokens, site_pages)

    def page_work(self, page_id):
        if page_id not in self.work:
            url = self.pages[page_id]["url"]
            site_pages = [self.pages[other]["url"] for other in self.to_analyze()]
            self.work[page_id] = PageWork(lambda check: self.worker_args(check, url, site_pages), self.memory)
        return self.work[page_id]

    async def run_static_check(self, check, page_id):
        found = STATIC_CHECKS[check]
        work = self.page_work(page_id)
        first = work.collected[found.check] is None
        analyzer = work.analyzers[found.check]
        collected = await work.collect(found.check)
        lands_on = None
        if found.check == "accessibility" and work.lands_on:
            lands_on = self.lands_on[page_id] = work.lands_on
            status = "lands on another page"
        elif collected and (found.check == "links" or analyzer.axe is not None):
            status = "checked"
        else:
            status = "failed"
        return {"check": check, "page": page_id, "status": status, "lands_on": lands_on,
                "collect_s": round(work.collect_s[found.check], 1) if first else 0.0}

    async def run_agent_task(self, task):
        runs = await run_task(AGENTS[task["agent"]], self.page_work(task["page"]), task["skills"], task["task"])
        lands_on = next((run.lands_on for run in runs if run.lands_on), None)
        if lands_on:
            self.lands_on[task["page"]] = lands_on
        return {**task, "status": task_status(runs), "error": next((run.error for run in runs if run.error), None),
                "lands_on": lands_on, "runs": [{"page": task["page"], **run.record()} for run in runs]}
