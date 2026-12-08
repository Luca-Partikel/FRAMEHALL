"""Checks of the harness itself; they need no running stack."""

from __future__ import annotations

from pathlib import Path

import pytest

from framehall_e2e.config import DEFAULT_REDIS_URL, ConfigError, load_config
from framehall_e2e.postgres import libpq_url
from framehall_e2e.server import check_core_bin, core_environment


def test_defaults_select_managed_mode_with_redis_database_14() -> None:
    config = load_config({})
    assert config.managed
    assert config.redis_url == DEFAULT_REDIS_URL
    assert config.redis_url.endswith("/14")


def test_base_url_selects_external_mode() -> None:
    config = load_config({"FRAMEHALL_E2E_BASE_URL": "https://media.example.com/"})
    assert not config.managed
    assert config.base_url == "https://media.example.com"


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("FRAMEHALL_E2E_BASE_URL", "media.example.com"),
        ("FRAMEHALL_E2E_STARTUP_TIMEOUT", "soon"),
        ("FRAMEHALL_E2E_STARTUP_TIMEOUT", "0"),
    ],
)
def test_invalid_configuration_is_rejected(variable: str, value: str) -> None:
    with pytest.raises(ConfigError, match=variable):
        load_config({variable: value})


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgresql+asyncpg://u:p@db:5432/x", "postgresql://u:p@db:5432/x"),
        ("postgres://u:p@db/x", "postgresql://u:p@db/x"),
        ("postgresql://u:p@db/x", "postgresql://u:p@db/x"),
    ],
)
def test_libpq_url(url: str, expected: str) -> None:
    assert libpq_url(url) == expected


def test_libpq_url_rejects_other_databases() -> None:
    with pytest.raises(ValueError, match="mysql"):
        libpq_url("mysql://u:p@db/x")


def test_missing_core_executable_explains_the_fix(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="uv sync --locked"):
        check_core_bin(tmp_path / "framehall")


def test_core_environment_drops_inherited_framehall_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FRAMEHALL_DATABASE_URL", "postgresql+asyncpg://leak@db/x")
    env = core_environment({"FRAMEHALL_SERVER_NAME": "E2E"})
    assert "FRAMEHALL_DATABASE_URL" not in env
    assert env["FRAMEHALL_SERVER_NAME"] == "E2E"
