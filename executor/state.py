import operator
from typing import Annotated, TypedDict

class Task(TypedDict):
    task: str  # its id, like t3
    agent: str
    page: str  # the page's id, like p3
    skills: list[str]

class State(TypedDict, total=False):
    request: str  # what the user asked for, the only thing the coordinator is sent
    plan: dict  # the coordinator's ExecutionPlan
    plan_usage: dict  # what the coordinator's model used
    error: str  # why the run stopped early, like when there is no plan
    pages: dict[str, dict]  # by id, like p3: the crawl's entry for the page
    static_tasks: list[dict]  # each static check on each page, in the order they run
    tasks: list[Task]  # each agent on each page, in the order they run
    static_runs: list[dict]  # how each static task ended
    reports: Annotated[list[dict], operator.add]  # each task's WorkerReport, added as its branch finishes
    report_path: str
