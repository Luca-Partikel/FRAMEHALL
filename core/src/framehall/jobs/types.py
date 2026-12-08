"""Job types, their handlers and the context a handler runs with.

A module declares each kind of background work once, with a typed payload::

    class AnalysePayload(BaseModel):
        media_version_id: uuid.UUID

    ANALYSE = JobType("media.analyse", AnalysePayload, queue="media", max_attempts=3)

    @ANALYSE.handler
    async def analyse(payload: AnalysePayload, context: JobContext) -> None: ...

and lists the module in ``framehall.jobs.registry.JOB_MODULES``. Handlers are
coroutines; blocking work goes through ``asyncio.to_thread`` or a subprocess.
A handler may run more than once for the same job (after a crash or a
retry), so it must be idempotent.

Work that recurs declares ``every``: the workers that serve its queue keep
one job of the type waiting, each due ``every`` after the previous one ended
(succeeded, failed or cancelled), so the cycle goes on after failures and
outages without anyone enqueueing it. Its payload is the model's defaults.
"""

from __future__ import annotations

import random
import re
import uuid
from collections.abc import Awaitable, Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from framehall.config import Settings
from framehall.jobs.models import (
    JOB_TYPE_MAX_LENGTH,
    JOB_TYPE_PATTERN,
    MAX_ATTEMPTS_LIMIT,
    PRIORITY_RANGE,
    QUEUE_PATTERN,
)

_JOB_TYPE = re.compile(JOB_TYPE_PATTERN)
_QUEUE = re.compile(QUEUE_PATTERN)
PROGRESS_MESSAGE_MAX = 200
# The shortest cycle of a periodic job type. Workers look for missing periodic
# jobs on every recovery pass (about every 5 s), which bounds shorter cycles.
MIN_EVERY = timedelta(seconds=1)

type Handler[P: BaseModel] = Callable[[P, JobContext], Awaitable[BaseModel | None]]


class JobError(Exception):
    """A handler failure whose code and message are safe to store and show to users.

    The worker records ``code`` and ``message`` on the job and retries it. Any
    exception that is not a ``JobError`` (nor an ``AppError`` or ``SourceError``,
    which declare the same) is recorded only as ``internal_error``: library
    messages carry SQL parameters, URLs and server paths, so their text stays in
    the server log. ``message`` must not contain secrets, URLs or paths.
    """

    code: str = "job_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code


class PermanentJobError(JobError):
    """A ``JobError`` that retrying cannot fix: the job fails at once."""

    code = "permanent_error"


def check_queue(queue: str) -> str:
    if not _QUEUE.fullmatch(queue):
        msg = f"invalid queue name {queue!r}: lowercase letters, digits and '_', at most 32"
        raise ValueError(msg)
    return queue


def check_priority(priority: int) -> int:
    low, high = PRIORITY_RANGE
    if not low <= priority <= high:
        msg = f"priority must be between {low} and {high}"
        raise ValueError(msg)
    return priority


class JobTypeRegistry:
    """Job types by name. ``JOB_TYPES`` is the one the application and workers use."""

    def __init__(self) -> None:
        self._types: dict[str, JobType[Any]] = {}

    def add(self, job_type: JobType[Any]) -> None:
        if job_type.name in self._types:
            msg = f"job type {job_type.name!r} is declared twice"
            raise ValueError(msg)
        self._types[job_type.name] = job_type

    def get(self, name: str) -> JobType[Any] | None:
        return self._types.get(name)

    def __iter__(self) -> Iterator[JobType[Any]]:
        return iter(list(self._types.values()))

    def handled(self, queue: str) -> list[str]:
        """Names of the job types on ``queue`` that have a handler, sorted."""
        return sorted(
            job_type.name
            for job_type in self._types.values()
            if job_type.queue == queue and job_type.has_handler
        )

    def periodic(self, queues: Iterable[str]) -> list[JobType[Any]]:
        """The periodic job types on ``queues`` that have a handler, by name."""
        wanted = set(queues)
        return sorted(
            (
                job_type
                for job_type in self._types.values()
                if job_type.every is not None and job_type.queue in wanted and job_type.has_handler
            ),
            key=lambda job_type: job_type.name,
        )


JOB_TYPES = JobTypeRegistry()


class JobType[P: BaseModel]:
    """A kind of background work with a typed payload and its defaults.

    ``retry_delay`` is the wait before the first retry; it doubles with every
    further attempt up to ``max_retry_delay``, with random jitter (half the
    delay fixed, half random) so that failed jobs do not retry in lockstep.
    ``pausable`` job types may be paused while running: their handler is
    cancelled and runs again from the start on resume, so it must be able to
    continue from where it stopped (a download that resumes, for example).
    ``every`` makes the type periodic (see the module documentation); pausing
    its waiting job pauses the cycle until it is resumed.
    ``cancellable`` job types may be cancelled by administrators through
    ``/api/v1/jobs``. Leave it off for jobs whose module keeps its own state
    for them and cancels them through its own API (playback, the Source
    Manager), and for periodic upkeep.
    ``personal`` job types serve one person's playback: the jobs API shows
    neither who started them nor what they work on (Security D-6, JA-2).
    """

    def __init__(
        self,
        name: str,
        payload: type[P],
        *,
        queue: str = "default",
        priority: int = 0,
        max_attempts: int = 3,
        timeout: timedelta | None = None,
        retry_delay: timedelta = timedelta(seconds=10),
        max_retry_delay: timedelta = timedelta(hours=1),
        pausable: bool = False,
        cancellable: bool = False,
        personal: bool = False,
        every: timedelta | None = None,
        registry: JobTypeRegistry = JOB_TYPES,
    ) -> None:
        if not _JOB_TYPE.fullmatch(name) or len(name) > JOB_TYPE_MAX_LENGTH:
            msg = f"invalid job type name {name!r}: dot-separated lowercase segments"
            raise ValueError(msg)
        if not 1 <= max_attempts <= MAX_ATTEMPTS_LIMIT:
            msg = f"max_attempts must be between 1 and {MAX_ATTEMPTS_LIMIT}"
            raise ValueError(msg)
        if timeout is not None and timeout <= timedelta(0):
            msg = "timeout must be positive"
            raise ValueError(msg)
        if retry_delay < timedelta(0) or max_retry_delay < retry_delay:
            msg = "retry delays must satisfy 0 <= retry_delay <= max_retry_delay"
            raise ValueError(msg)
        if every is not None:
            if every < MIN_EVERY:
                msg = f"every must be at least {MIN_EVERY}"
                raise ValueError(msg)
            try:
                payload.model_validate({})
            except ValidationError as exc:
                msg = f"periodic job type {name!r} needs a payload whose fields all have defaults"
                raise ValueError(msg) from exc
        self.name = name
        self.payload = payload
        self.queue = check_queue(queue)
        self.priority = check_priority(priority)
        self.max_attempts = max_attempts
        self.timeout = timeout
        self.retry_delay = retry_delay
        self.max_retry_delay = max_retry_delay
        self.pausable = pausable
        self.cancellable = cancellable
        self.personal = personal
        self.every = every
        self._handler: Handler[P] | None = None
        registry.add(self)

    def __repr__(self) -> str:
        return f"JobType({self.name!r}, queue={self.queue!r})"

    def handler(self, func: Handler[P]) -> Handler[P]:
        """Decorator: register the coroutine that runs jobs of this type."""
        if self._handler is not None:
            msg = f"job type {self.name!r} already has a handler"
            raise ValueError(msg)
        self._handler = func
        return func

    @property
    def has_handler(self) -> bool:
        return self._handler is not None

    def parse(self, payload_data: dict[str, Any]) -> P:
        """The stored payload as the declared model; raises ``pydantic.ValidationError``."""
        return self.payload.model_validate(payload_data)

    async def call(self, payload: P, context: JobContext) -> BaseModel | None:
        if self._handler is None:
            msg = f"job type {self.name!r} has no handler"
            raise RuntimeError(msg)
        return await self._handler(payload, context)

    def backoff(self, attempt: int) -> timedelta:
        """How long to wait after failed attempt number ``attempt`` (1-based)."""
        exponent = max(0, attempt - 1)
        ceiling = self.max_retry_delay.total_seconds()
        delay = min(self.retry_delay.total_seconds() * 2.0**exponent, ceiling)
        return timedelta(seconds=delay / 2 + random.uniform(0, delay / 2))  # noqa: S311 - jitter, not security


@dataclass
class Progress:
    current: float
    total: float | None = None
    message: str | None = None

    def as_json(self) -> dict[str, Any]:
        return {"current": self.current, "total": self.total, "message": self.message}


@dataclass
class JobContext:
    """What a handler knows about the job it runs, and how it reports progress.

    ``sessions`` opens database sessions on the worker's engine; a handler
    commits its own work. ``settings`` are the worker's settings.
    """

    job_id: uuid.UUID
    job_type: str
    attempt: int
    max_attempts: int
    sessions: async_sessionmaker[AsyncSession] = field(repr=False)
    _report: Callable[[Progress], Awaitable[None]] = field(repr=False)
    _settings: Callable[[], Settings] = field(repr=False)

    @property
    def is_last_attempt(self) -> bool:
        return self.attempt >= self.max_attempts

    @property
    def settings(self) -> Settings:
        return self._settings()

    async def report_progress(
        self, current: float, total: float | None = None, message: str | None = None
    ) -> None:
        """Record progress (``current`` of ``total`` units); written at most once a second."""
        if current < 0 or (total is not None and total <= 0):
            msg = "progress needs current >= 0 and total > 0"
            raise ValueError(msg)
        if message is not None:
            message = message[:PROGRESS_MESSAGE_MAX]
        await self._report(Progress(current, total, message))
