import operator
from typing import Annotated, TypedDict

class Task(TypedDict):
    task: str  # its id, like t3
    agent: str
    page: str  # the page's id, like p3
    skills: list[str]

class StaticTask(TypedDict):
    check: str  # the static check, like axe
    page: str  # the page's id, like p3

class StaticCall(StaticTask):
    site: dict  # the site file and the plan, which the impact ratings and the stop at the first fail need
    plan: dict

class Part(Task):
    part: str  # its id, like t3.2
    batch: str | None  # like 2 of 3, when the task has more than one part
    needs: dict[str, list[str]]  # by item id, in page order: the skills it needs an answer for
    known: int  # the task's (item, skill) pairs judged on an earlier page, counted on its first part
    collect_s: float  # the time the page's tools took for the task, counted on its first part

def first(kept, new):
    return kept or new

class State(TypedDict, total=False):
    run: dict  # the command line's settings, which a resumed run uses again
    site: dict  # the site file, as read at the start
    plan: dict  # the orchestrator's SitePlan: areas, matrix, added personas, areas left out
    plan_usage: dict  # what the coordinator's model used
    error: str  # why the run stopped early, like when there is no plan
    crawl: dict  # when it started, whether a saved crawl was reused, and how long it took
    pages: dict[str, dict]  # by id, like p3: the crawl's entry for the page
    static_tasks: list[StaticTask]  # each static check on each page of the agent that calls it, in the order they run
    tasks: list[Task]  # each agent on each page, in the order they run
    turns: list[str]  # the agents, in the plan's order: each runs on all its pages before the next one
    turn: int  # the index of the agent whose turn it is
    static_runs: Annotated[list[dict], operator.add]  # how each static task ended, with what its agent's model used
    stopped: Annotated[str, first]  # why the run stopped at the first fail, when the site file asks it to
    items: dict[str, dict]  # each distinct item, by what the agent is shown of it: every page it is on, and its owner
    parts: list[Part]  # each branch of the current turn to run
    reports: Annotated[list[dict], operator.add]  # each part's WorkerReport, and each task's with no part to run
    report_path: str
