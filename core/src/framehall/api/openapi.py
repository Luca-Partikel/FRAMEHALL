"""The checked-in OpenAPI document (``core/openapi.json``), WP-B8.

Studio and the Apple apps generate their API types from ``core/openapi.json``.
``framehall openapi --output openapi.json`` writes it; the test suite (and so
CI) fails when the file no longer matches the code, so every API change
carries its regenerated document.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.routing import APIRoute

# Placeholder: building the document needs settings but no connection.
_EXPORT_DATABASE_URL = "postgresql+asyncpg://openapi@127.0.0.1/openapi"


def operation_id(route: APIRoute) -> str:
    """The OpenAPI operationId: the endpoint function's name (unique, see the tests)."""
    return route.name


def openapi_document() -> dict[str, Any]:
    from framehall.app import create_app
    from framehall.config import Settings

    settings = Settings.model_validate({"database_url": _EXPORT_DATABASE_URL})
    document: dict[str, Any] = create_app(settings).openapi()
    return document


def render(document: dict[str, Any]) -> str:
    """Stable text form: two-space indentation, keys in FastAPI's order, final newline."""
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def export(path: Path) -> None:
    path.write_text(render(openapi_document()), encoding="utf-8")


def is_current(path: Path) -> bool:
    try:
        stored = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    return stored == render(openapi_document())
