"""Job types of the download manager; the handlers are in ``framehall.sources.jobs``.

- ``sources.download``: one attempt of one download. The download row
  carries the state, retries and time limit (``downloads.model``), so the
  job has a single attempt: a worker that crashes leaves a failed job, and
  the next tick puts the download back in the queue (``interrupt``). A
  worker that stops normally returns the job to the queue, and the attempt
  continues on the next worker.
- ``sources.tick``: starts due retries, stops attempts past their time
  limit and finds attempts whose worker died. It schedules itself while any
  download is unfinished.
- ``sources.cleanup``: deletes the work directory of a cancelled download
  once no attempt runs any more. The API process cannot: only the
  ``downloader`` container mounts the destination folders read-write.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Final

from pydantic import BaseModel

from framehall.jobs.types import JobType

QUEUE: Final = "sources"


class DownloadPayload(BaseModel):
    download_id: uuid.UUID


class TickPayload(BaseModel):
    pass


DOWNLOAD = JobType(
    "sources.download",
    DownloadPayload,
    queue=QUEUE,
    max_attempts=1,
    # The attempt has its own time limit (``SourcesSettings``); this only
    # catches a handler that hangs past the longest allowed limit.
    timeout=timedelta(days=7, minutes=10),
)

TICK = JobType("sources.tick", TickPayload, queue=QUEUE, max_attempts=3)

CLEANUP = JobType(
    "sources.cleanup",
    DownloadPayload,
    queue=QUEUE,
    max_attempts=10,
    retry_delay=timedelta(seconds=30),
    max_retry_delay=timedelta(minutes=10),
)


def attempt_key(download_id: uuid.UUID) -> str:
    return f"source-download:{download_id}"


def cleanup_key(download_id: uuid.UUID) -> str:
    return f"source-cleanup:{download_id}"
