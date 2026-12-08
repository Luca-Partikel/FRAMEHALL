"""The list of modules that define database models.

Alembic, the test suite and anything that needs the complete schema call
``load_models()`` so every table is registered on ``Base.metadata``. Modules
are named as strings: the database layer must not import the feature
modules that build on it (docs/ARCHITECTURE.md §4).

A module that adds models adds exactly one line to ``MODEL_MODULES``.
"""

from __future__ import annotations

import importlib

from sqlalchemy import MetaData

from framehall.db.base import Base

MODEL_MODULES: tuple[str, ...] = (
    "framehall.server.models",
    "framehall.users.models",
    "framehall.profiles.models",
    "framehall.auth.models",
    "framehall.jobs.models",
    "framehall.library.models",
    "framehall.playback.models",
    "framehall.sources.tables",
    "framehall.offline.models",
)


def load_models() -> MetaData:
    """Import every model module and return the complete metadata."""
    for name in MODEL_MODULES:
        importlib.import_module(name)
    return Base.metadata
