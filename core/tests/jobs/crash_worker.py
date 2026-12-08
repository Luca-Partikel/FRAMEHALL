"""A worker process for the crash test: ``python -m tests.jobs.crash_worker URL MARKER``.

It runs one job type, ``test.block``, whose handler writes the job id to the
MARKER file and then waits forever, so the test can kill the process while
the job holds a lease.
"""

from __future__ import annotations

import asyncio
import sys
from datetime import timedelta
from pathlib import Path

from sqlalchemy.ext.asyncio import create_async_engine

from framehall.db.session import create_sessionmaker
from framehall.jobs import JobContext, JobType
from framehall.jobs.types import JobTypeRegistry
from framehall.jobs.worker import Worker, WorkerConfig
from tests.jobs.conftest import Note

LEASE = timedelta(seconds=2)


async def main(database_url: str, marker: Path) -> None:
    registry = JobTypeRegistry()
    block = JobType("test.block", Note, registry=registry)

    @block.handler
    async def handle(payload: Note, context: JobContext) -> None:
        await asyncio.to_thread(marker.write_text, str(context.job_id), encoding="utf-8")
        await asyncio.Event().wait()

    engine = create_async_engine(database_url)
    config = WorkerConfig(queues={"default": 1}, lease=LEASE, poll_interval=0.1, retention=None)
    await Worker(create_sessionmaker(engine), config, registry=registry, name="doomed").run()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], Path(sys.argv[2])))
