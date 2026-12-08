"""The list of modules that declare job types.

The API process and every worker call ``load_job_types()`` so that all job
types (and, in workers, their handlers) are registered on ``JOB_TYPES``.
Modules are named as strings, like ``framehall.db.registry``: the job
framework must not import the feature modules that use it.

A module that declares job types adds exactly one line to ``JOB_MODULES``.
"""

from __future__ import annotations

import importlib

from framehall.jobs.types import JOB_TYPES, JobTypeRegistry

JOB_MODULES: tuple[str, ...] = (
    "framehall.library.scan",
    "framehall.library.keyframes",
    "framehall.media.streaming.jobs",
    "framehall.media.streaming.copy_jobs",
    "framehall.sources.jobs",
    "framehall.library.matching",
    # No job types: registers Backend's reporter of download copies.
    "framehall.offline.copies",
)


def load_job_types() -> JobTypeRegistry:
    """Import every job module and return the registry of job types."""
    for name in JOB_MODULES:
        importlib.import_module(name)
    return JOB_TYPES
