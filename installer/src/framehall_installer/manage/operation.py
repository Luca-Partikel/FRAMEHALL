"""Running a maintenance operation: tasks in order, with events and the log.

An operation reports the same events as an installation (plan/runner.py),
so the command line prints it the same way and the log file records it.
When a task fails, the operation's ``recover`` puts things back as far as
it can (an update rolls back) and says what it did.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from framehall_installer.plan.runlog import LOG_PATH, logging_emit, open_log
from framehall_installer.plan.runner import Emit, EventKind, RunEvent, ShouldAbort

Log = Callable[[str], None]


class OperationError(Exception):
    """A task cannot finish; the message says why and what to do."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Task:
    title: str
    action: Callable[[Log], None]
    details: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True, kw_only=True)
class Operation:
    # Short name for the log, such as "backup" or "update".
    name: str
    title: str
    tasks: tuple[Task, ...]
    success: str
    # After a failed task: undo what can be undone; returns what it did.
    recover: Callable[[Log], str] | None = None
    # Last, however the operation ended: release what the tasks hold open.
    cleanup: Callable[[], None] | None = None


def run_operation(
    operation: Operation,
    emit: Emit,
    should_abort: ShouldAbort = lambda: False,
    *,
    log_path: str | None = LOG_PATH,
) -> bool:
    """Run the tasks in order; True when every task finished."""
    try:
        log_file = open_log(log_path)
    except OSError as exc:
        emit(RunEvent(kind=EventKind.FAILED, message=f"Cannot open the log file {log_path}: {exc}"))
        return False
    try:
        return _run(operation, logging_emit(emit, log_file, operation=operation.name), should_abort)
    finally:
        if operation.cleanup is not None:
            operation.cleanup()
        if log_file is not None:
            log_file.close()


def _run(operation: Operation, emit: Emit, should_abort: ShouldAbort) -> bool:
    for index, task in enumerate(operation.tasks):
        if should_abort():
            emit(RunEvent(kind=EventKind.ABORTED, message=f"Stopped before step {index + 1}."))
            return False
        emit(RunEvent(kind=EventKind.STEP_STARTED, step=index, message=task.title))

        def log(line: str, index: int = index) -> None:
            emit(RunEvent(kind=EventKind.LOG, step=index, message=line))

        try:
            task.action(log)
        except Exception as exc:  # any failure must reach recovery and the log
            message = f"{task.title} failed: {exc}"
            if not message.endswith("."):
                message += "."
            if operation.recover is not None:
                emit(RunEvent(kind=EventKind.LOG, step=index, message=f"failed: {exc}"))
                try:
                    message += f" {operation.recover(log)}"
                except Exception as recovery:  # report it, do not mask the failure
                    message += f" Putting things back failed too: {recovery}"
            emit(RunEvent(kind=EventKind.FAILED, step=index, message=message))
            return False
        emit(RunEvent(kind=EventKind.STEP_FINISHED, step=index, message=task.title))
    emit(RunEvent(kind=EventKind.FINISHED, message=operation.success))
    return True
