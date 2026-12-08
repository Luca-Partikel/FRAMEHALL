"""Download manager domain logic (WP-S5): queue, states, retries, progress,
time limits, storage checks and file name templates.

Pure logic without database access or workers. The job framework (WP-B5,
ADR-0005) persists ``Download`` records and runs the attempts; see
``docs/sources/DOWNLOADS.md``.
"""

from framehall.sources.downloads.model import (
    FINAL_STATES,
    TIME_LIMIT_EXCEEDED,
    Download,
    DownloadState,
    Priority,
)
from framehall.sources.downloads.progress import AttemptGuard, ProgressMeter, ProgressReport
from framehall.sources.downloads.retry import INTERRUPTED, DownloadFailure, RetryPolicy, classify
from framehall.sources.downloads.scheduler import QueueLimits, SchedulePlan, plan, queue_order
from framehall.sources.downloads.storage import (
    StorageCheck,
    StoragePolicy,
    StorageStatus,
    check_space,
    read_storage,
)
from framehall.sources.downloads.templates import (
    DEFAULT_TEMPLATE,
    FilenameTemplate,
    TemplateValues,
)

__all__ = [
    "DEFAULT_TEMPLATE",
    "FINAL_STATES",
    "INTERRUPTED",
    "TIME_LIMIT_EXCEEDED",
    "AttemptGuard",
    "Download",
    "DownloadFailure",
    "DownloadState",
    "FilenameTemplate",
    "Priority",
    "ProgressMeter",
    "ProgressReport",
    "QueueLimits",
    "RetryPolicy",
    "SchedulePlan",
    "StorageCheck",
    "StoragePolicy",
    "StorageStatus",
    "TemplateValues",
    "check_space",
    "classify",
    "plan",
    "queue_order",
    "read_storage",
]
