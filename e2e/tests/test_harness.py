"""Checks of the harness itself; they need no running stack."""

from __future__ import annotations

import ipaddress
from pathlib import Path

import httpx
import pytest

from framehall_e2e.api import expect, new_password, next_client_address
from framehall_e2e.config import DEFAULT_REDIS_URL, ConfigError, load_config
from framehall_e2e.postgres import libpq_url
from framehall_e2e.server import check_core_bin, core_environment


def test_defaults_select_managed_mode_with_redis_database_14() -> None:
    config = load_config({})
    assert config.managed
    assert config.redis_url == DEFAULT_REDIS_URL
    assert config.redis_url.endswith("/14")


def test_base_url_selects_external_mode() -> None:
    config = load_config(
        {
            "FRAMEHALL_E2E_BASE_URL": "https://media.example.com/",
            "FRAMEHALL_E2E_SETUP_TOKEN": " fhs_example \n",
        }
    )
    assert not config.managed
    assert config.base_url == "https://media.example.com"
    assert config.setup_token == "fhs_example"  # noqa: S105 - a placeholder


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


def test_client_addresses_are_unique_and_never_routed() -> None:
    benchmark = ipaddress.ip_network("198.18.0.0/15")
    addresses = [next_client_address() for _ in range(50)]
    assert len(set(addresses)) == 50
    assert all(ipaddress.ip_address(address) in benchmark for address in addresses)


def test_passwords_are_long_enough_for_administrators() -> None:
    assert len(new_password()) >= 15


def _response(status: int, body: str, content_type: str) -> httpx.Response:
    request = httpx.Request("GET", "http://framehall.test/api/v1/x")
    return httpx.Response(
        status, content=body.encode(), headers={"content-type": content_type}, request=request
    )


def test_expect_checks_status_and_problem_code() -> None:
    problem = _response(403, '{"code": "permission_denied"}', "application/problem+json")
    assert expect(problem, 403, "permission_denied") == {"code": "permission_denied"}
    with pytest.raises(AssertionError, match="expected 200"):
        expect(problem, 200)
    with pytest.raises(AssertionError, match="expected problem code 'csrf_failed'"):
        expect(problem, 403, "csrf_failed")
    plain = _response(403, '{"code": "permission_denied"}', "application/json")
    with pytest.raises(AssertionError, match="problem code"):
        expect(plain, 403, "permission_denied")
