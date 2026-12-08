"""Shared pytest fixtures."""

from __future__ import annotations

import pytest

from tests.helpers import SYSTEMS


@pytest.fixture(params=[path.name for path in SYSTEMS])
def system_name(request: pytest.FixtureRequest) -> str:
    name: str = request.param
    return name
