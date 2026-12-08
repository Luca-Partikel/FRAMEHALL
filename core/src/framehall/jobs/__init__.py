"""Persistent background jobs (ADR-0005): the only way modules schedule work.

Declare a ``JobType`` with a typed payload and a handler, schedule it with
``enqueue`` inside the transaction that needs it, and call ``wake_workers``
after the commit. ``framehall worker`` runs the handlers.
"""

from framehall.jobs.models import Job, JobEvent, JobInterruption, JobState
from framehall.jobs.service import (
    JobNotFoundError,
    JobStateConflictError,
    cancel_job,
    enqueue,
    get_job,
    pause_job,
    resume_job,
    wake_workers,
)
from framehall.jobs.types import JOB_TYPES, JobContext, JobError, JobType, PermanentJobError

__all__ = [
    "JOB_TYPES",
    "Job",
    "JobContext",
    "JobError",
    "JobEvent",
    "JobInterruption",
    "JobNotFoundError",
    "JobState",
    "JobStateConflictError",
    "JobType",
    "PermanentJobError",
    "cancel_job",
    "enqueue",
    "get_job",
    "pause_job",
    "resume_job",
    "wake_workers",
]
