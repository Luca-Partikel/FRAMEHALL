"""Snapshots of every installer screen on a recorded Debian 12 system (100x34)."""

from __future__ import annotations

import pytest
from textual.pilot import Pilot
from textual.widgets import Checkbox, Input

from framehall_installer.detect.installation import ExistingInstallation
from tests.tui_support import Step, assert_snapshot, fixture_report, make_app, run_app


async def _direct_with_plain_http(pilot: Pilot[None]) -> None:
    await pilot.click("#direct")
    await pilot.pause()
    pilot.app.screen.query_one("#plain-http", Checkbox).value = True


async def _system_data_root(pilot: Pilot[None]) -> None:
    field = pilot.app.screen.query_one("#data-root", Input)
    field.value = "/etc/framehall"


async def _wrong_key(pilot: Pilot[None]) -> None:
    field = pilot.app.screen.query_one("#tmdb-key", Input)
    field.value = "not-a-key"


SCREENS: dict[str, list[Step]] = {
    "welcome": [],
    "system-check": ["#check"],
    "system-in-flow": ["#standard"],
    "review-standard": ["#standard", "#continue", "#continue"],
    "review-standard-end": ["#standard", "#continue", "#continue", "key:end"],
    "progress-finished": ["#standard", "#continue", "#continue", "#install"],
    "storage": ["#advanced", "#continue"],
    "storage-system-directory": ["#advanced", "#continue", _system_data_root],
    "network-https": ["#advanced", "#continue", "#continue"],
    "network-direct-plain-http": [
        "#advanced",
        "#continue",
        "#continue",
        _direct_with_plain_http,
    ],
    "review-advanced-direct": [
        "#advanced",
        "#continue",
        "#continue",
        _direct_with_plain_http,
        "#continue",
        "#continue",
    ],
    "metadata": ["#standard", "#continue"],
    "metadata-wrong-key": ["#standard", "#continue", _wrong_key],
    "help-network": ["#advanced", "#continue", "#continue", "key:f1"],
    "quit-confirmation": ["key:ctrl+q"],
}


@pytest.mark.parametrize("name", list(SCREENS))
def test_screen(name: str) -> None:
    assert_snapshot(name, run_app(make_app(), SCREENS[name]))


def test_screen_existing_installation() -> None:
    report, _ = fixture_report()
    existing = ExistingInstallation(
        data_root="/srv/framehall",
        data_root_exists=True,
        directories=("config", "database"),
        containers=(),
        volumes=(),
    )
    assert report.existing_installation is not None
    app = make_app(change={"existing_installation": existing})
    assert_snapshot("welcome-existing-installation", run_app(app, []))


def test_screen_blocked_review() -> None:
    app = make_app(system="ubuntu-24.04-minimal.json", change={"running_as_root": False})
    assert_snapshot(
        "review-blocked-not-root", run_app(app, ["#standard", "#continue", "#continue"])
    )
