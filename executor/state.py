import operator
from typing import Annotated, TypedDict

class Task(TypedDict):
    task: str  # its id, like t3
    agent: str
    page: str  # the page's id, like p3
    skills: list[str]

class Part(Task):
    part: str  # its id, like t3.2
    batch: str | None  # like 2 of 3, when the task has more than one part
    needs: dict[str, list[str]]  # by item id, in page order: the skills it needs an answer for
    known: int  # the task's (item, skill) pairs judged on an earlier page, counted on its first part
    collect_s: float  # the time the page's tools took for the task, counted on its first part

class State(TypedDict, total=False):
    run: dict  # the command line's settings, which a resumed run uses again
    request: str  # what the user asked for, the only thing the coordinator is sent
    plan: dict  # the coordinator's ExecutionPlan
    plan_usage: dict  # what the coordinator's model used
    error: str  # why the run stopped early, like when there is no plan
    crawl: dict  # when it started, whether a saved crawl was reused, and how long it took
    pages: dict[str, dict]  # by id, like p3: the crawl's entry for the page
    static_tasks: list[dict]  # each static check on each page, in the order they run
    tasks: list[Task]  # each agent on each page, in the order they run
    static_runs: list[dict]  # how each static task ended
    items: dict[str, dict]  # each distinct item, by what the agent is shown of it: every page it is on, and its owner
    parts: list[Part]  # each branch to run
    reports: Annotated[list[dict], operator.add]  # each part's WorkerReport, and each task's with no part to run
    report_path: str
