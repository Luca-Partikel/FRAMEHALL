"""Running a plan, and the preview that runs it without changing anything.

A runner reports progress as events, so the TUI can show a live log and the
same plan can later run without a terminal. The executor that changes the
system follows with WP-I6; this version ships only :class:`PreviewRunner`.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from framehall_installer.plan.plan import Plan


class EventKind(StrEnum):
    STEP_STARTED = "step_started"
    LOG = "log"
    STEP_FINISHED = "step_finished"
    FINISHED = "finished"
    FAILED = "failed"
    ABORTED = "aborted"


@dataclass(frozen=True, slots=True, kw_only=True)
class RunEvent:
    kind: EventKind
    message: str
    # Index into plan.steps, None for events about the whole run.
    step: int | None = None


Emit = Callable[[RunEvent], None]
ShouldAbort = Callable[[], bool]


class Runner(Protocol):
    # True when the runner changes nothing on the system.
    preview: bool

    def run(self, plan: Plan, emit: Emit, should_abort: ShouldAbort) -> None:
        """Run every step in order. Stop before the next step once ``should_abort()``."""


class PreviewRunner:
    """Walks through the plan and logs what each step would do."""

    preview = True

    def __init__(self, *, step_delay: float = 0.0, sleep: Callable[[float], None] = time.sleep):
        self._step_delay = step_delay
        self._sleep = sleep

    def run(self, plan: Plan, emit: Emit, should_abort: ShouldAbort) -> None:
        for index, step in enumerate(plan.steps):
            if should_abort():
                emit(
                    RunEvent(
                        kind=EventKind.ABORTED,
                        message=f"Stopped before step {index + 1}. Nothing was changed.",
                    )
                )
                return
            emit(RunEvent(kind=EventKind.STEP_STARTED, step=index, message=step.title))
            for detail in step.details:
                emit(RunEvent(kind=EventKind.LOG, step=index, message=f"would: {detail}"))
            if self._step_delay:
                self._sleep(self._step_delay)
            emit(RunEvent(kind=EventKind.STEP_FINISHED, step=index, message=step.title))
        emit(
            RunEvent(
                kind=EventKind.FINISHED,
                message=f"Preview complete: {len(plan.steps)} steps. Nothing was changed.",
            )
        )
