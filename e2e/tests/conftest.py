"""Fixtures for the end-to-end suite.

See ``e2e/README.md`` for the two modes (managed and external) and the
environment variables.
"""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest

from framehall_e2e.api import Account
from framehall_e2e.config import ConfigError, HarnessConfig, load_config
from framehall_e2e.flows import SetupRecord, run_first_setup
from framehall_e2e.stack import Stack, external_stack, managed_stack


def pytest_report_header() -> list[str]:
    try:
        harness = load_config()
    except ConfigError as exc:
        return [f"framehall e2e: invalid configuration: {exc}"]
    if harness.managed:
        return [f"framehall e2e: managed stack, core executable {harness.core_bin}"]
    return [f"framehall e2e: external stack at {harness.base_url}"]


@pytest.fixture(scope="session")
def config() -> HarnessConfig:
    return load_config()


@pytest.fixture(scope="session")
def stack(config: HarnessConfig, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Stack]:
    if not config.managed:
        yield external_stack(config)
        return
    with managed_stack(config, tmp_path_factory.mktemp("stack")) as value:
        yield value


@pytest.fixture(scope="session")
def managed(stack: Stack) -> Stack:
    """The stack, for tests that need to control or read the server process."""
    if stack.server is None:
        pytest.skip("external stack: the server process is not controlled by the harness")
    return stack


@pytest.fixture
def api(stack: Stack) -> Iterator[httpx.Client]:
    with httpx.Client(base_url=stack.base_url, timeout=10.0) as client:
        yield client


@pytest.fixture(scope="session")
def first_setup(stack: Stack) -> tuple[Account, SetupRecord]:
    """The first-run setup, done once per stack (it can only happen once)."""
    if stack.config_dir is None and stack.setup_token is None:
        pytest.skip("external stack without FRAMEHALL_E2E_SETUP_TOKEN: setup cannot run")
    return run_first_setup(stack)


@pytest.fixture(scope="session")
def owner(first_setup: tuple[Account, SetupRecord]) -> Account:
    """The SUPERADMIN created by the first-run setup."""
    return first_setup[0]
