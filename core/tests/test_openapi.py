"""The checked-in OpenAPI document (WP-B8)."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import httpx
import pytest

from framehall.api.openapi import is_current, openapi_document, render
from framehall.cli import main

CHECKED_IN = Path(__file__).resolve().parents[1] / "openapi.json"
REGENERATE = "cd core && uv run framehall openapi --output openapi.json"


def test_the_checked_in_document_is_current() -> None:
    assert is_current(CHECKED_IN), f"core/openapi.json is stale or missing: run `{REGENERATE}`"


def test_operation_ids_are_unique_endpoint_names() -> None:
    operations = [
        operation["operationId"]
        for path in openapi_document()["paths"].values()
        for operation in path.values()
    ]
    duplicates = [name for name, count in Counter(operations).items() if count > 1]
    assert not duplicates, f"rename these endpoint functions: {duplicates}"
    assert all(re.fullmatch(r"[a-z][a-z0-9_]*", name) for name in operations)


async def test_the_server_serves_the_exported_document(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/v1/openapi.json")
    assert response.status_code == 200
    # The document does not depend on the server's settings.
    assert response.json() == openapi_document()


def test_the_cli_writes_and_checks_the_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("FRAMEHALL_DATABASE_URL", raising=False)  # needs no configuration
    target = tmp_path / "openapi.json"
    assert main(["openapi", "--check", str(target)]) == 1  # missing
    assert main(["openapi", "--output", str(target)]) == 0
    assert main(["openapi", "--check", str(target)]) == 0
    assert target.read_text(encoding="utf-8") == render(openapi_document())

    stale = json.loads(target.read_text(encoding="utf-8"))
    stale["paths"].pop("/api/v1/users")
    target.write_text(render(stale), encoding="utf-8")
    capsys.readouterr()
    assert main(["openapi", "--check", str(target)]) == 1
    assert "uv run framehall openapi --output openapi.json" in capsys.readouterr().err

    assert main(["openapi"]) == 0
    assert json.loads(capsys.readouterr().out) == openapi_document()
