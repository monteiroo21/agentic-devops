import operator
from typing import Annotated, TypedDict

class Task(TypedDict):
    task: str  # its id, like t3
    agent: str
    page: str  # the page's id, its path like /tours/
    skills: list[str]

class StaticTask(TypedDict):
    check: str  # the static check, like axe
    page: str  # the page's id, its path like /tours/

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
    brief: dict  # the site's brief, its header and its text, when the run starts from one
    site: dict  # the site file, as read at the start or as the orchestrator wrote it from the brief
    plan: dict  # the orchestrator's SitePlan: journeys, areas, matrix, added personas, areas left out, hand-offs
    plan_usage: dict  # what the coordinator's model used
    error: str  # why the run stopped early, like when there is no plan
    crawl: dict  # when it started, the file it is saved in, whether it was reused, and how long it took
    pages: dict[str, dict]  # by id, its path like /tours/: the crawl's entry for the page
    static_tasks: Annotated[list[StaticTask], operator.add]
    tasks: Annotated[list[Task], operator.add]
    turn: int  # the index of the hand-off whose turn it is
    static_runs: Annotated[list[dict], operator.add]  # how each static task ended, with what its agent's model used
    stopped: Annotated[str, first]  # why the run stopped at the first fail, when the site file asks it to
    items: dict[str, dict]  # each distinct item, by what the agent is shown of it: every page it is on, and its owner
    parts: list[Part]  # each branch of the current turn to run
    reports: Annotated[list[dict], operator.add]  # each part's WorkerReport, and each task's with no part to run
    report_path: str
