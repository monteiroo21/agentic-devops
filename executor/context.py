import asyncio
from argparse import Namespace
from dataclasses import dataclass
from executor.workspace import Workspace

@dataclass
class Context:
    args: Namespace  # the command line's
    lead: Namespace  # the coordinator's model
    workspace: Workspace
    slots: asyncio.Semaphore
    thread_id: str  # the run's id in the checkpoints
    started_at: str
    start: float  # perf_counter at the start, for the report's durations
    resumed: bool = False  # whether it goes on with a run that stopped, so the durations only count this process
