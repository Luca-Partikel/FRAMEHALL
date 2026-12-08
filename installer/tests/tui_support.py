"""Running the Textual app in tests, and plain-text snapshots of its screens.

The snapshots are the screen as text (what a terminal shows without colours),
stored in tests/snapshots/. They catch layout and wording changes and stay
readable in a review. Colours and selection states are checked with widget
assertions in test_tui_flow.py instead.

Update them after an intended change with:

    FRAMEHALL_UPDATE_SNAPSHOTS=1 uv run pytest tests/test_tui_snapshots.py
"""

from __future__ import annotations

import asyncio
import difflib
import io
import os
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from rich.console import Console
from textual.pilot import Pilot

from framehall_installer.detect.host import ReplayHost
from framehall_installer.detect.report import SystemReport, collect_system_report
from framehall_installer.detect.storage import space_for_path
from framehall_installer.plan.runner import PreviewRunner, Runner
from framehall_installer.tui.app import InstallerApp
from tests.helpers import system_recording

SNAPSHOTS = Path(__file__).parent / "snapshots"
SIZE = (100, 34)


def fixture_report(name: str = "debian-12-docker.json") -> tuple[SystemReport, ReplayHost]:
    host = ReplayHost(system_recording(name))
    return collect_system_report(host), host


def make_app(
    *,
    system: str = "debian-12-docker.json",
    runner: Runner | None = None,
    change: dict[str, Any] | None = None,
) -> InstallerApp:
    """The installer on a recorded system; ``change`` replaces report fields."""
    report, host = fixture_report(system)
    if change:
        report = replace(report, **change)
    return InstallerApp(
        report=report,
        measure=lambda path: space_for_path(host, path, report.mounts),
        runner=runner or PreviewRunner(),
    )


def screen_text(app: InstallerApp) -> str:
    """The current screen as plain text, like Textual's SVG screenshot without styles."""
    width, height = app.size
    console = Console(
        width=width,
        height=height,
        file=io.StringIO(),
        force_terminal=True,
        color_system="truecolor",
        record=True,
        legacy_windows=False,
        safe_box=False,
    )
    # The same private calls as App.export_screenshot; Textual is pinned by uv.lock.
    console.print(
        app.screen._compositor.render_update(
            full=True, screen_stack=app._background_screens, simplify=True
        )
    )
    lines = console.export_text(styles=False).splitlines()
    return "\n".join(line.rstrip() for line in lines) + "\n"


Step = str | Callable[[Pilot[None]], Awaitable[None]]


async def drive(pilot: Pilot[None], steps: Sequence[Step]) -> None:
    """Click "#id" selectors, press "key:<key>", or run a coroutine function."""
    for step in steps:
        if isinstance(step, str) and step.startswith("key:"):
            await pilot.press(step.removeprefix("key:"))
        elif isinstance(step, str):
            await pilot.click(step)
        else:
            await step(pilot)
        await settle(pilot)


async def settle(pilot: Pilot[None]) -> None:
    await pilot.pause()
    await pilot.app.workers.wait_for_complete()
    await pilot.pause()


async def stable_text(pilot: Pilot[None], attempts: int = 40) -> str:
    """The screen once it stops changing.

    A busy machine can take a snapshot between a layout change and the
    scrolling that follows it; waiting for two equal frames makes the
    result independent of timing.
    """
    app = pilot.app
    text = screen_text(app)  # type: ignore[arg-type]
    for _ in range(attempts):
        await pilot.pause(0.05)
        again = screen_text(app)  # type: ignore[arg-type]
        if again == text:
            return text
        text = again
    return text


def run_app(
    app: InstallerApp,
    steps: Sequence[Step],
    check: Callable[[InstallerApp, Pilot[None]], Awaitable[None]] | None = None,
) -> str:
    """Drive the app headless; return the final screen as text."""

    async def main() -> str:
        async with app.run_test(size=SIZE) as pilot:
            await settle(pilot)
            await drive(pilot, steps)
            text = await stable_text(pilot)
            if check is not None:
                await check(app, pilot)
            return text

    return asyncio.run(main())


def assert_snapshot(name: str, text: str) -> None:
    path = SNAPSHOTS / f"{name}.txt"
    if os.environ.get("FRAMEHALL_UPDATE_SNAPSHOTS") == "1" or not path.exists():
        if os.environ.get("CI") and not path.exists():
            msg = f"snapshot {path.name} is missing; create it locally and commit it"
            raise AssertionError(msg)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return
    expected = path.read_text(encoding="utf-8")
    if text != expected:
        diff = "\n".join(
            difflib.unified_diff(
                expected.splitlines(),
                text.splitlines(),
                fromfile=f"snapshots/{path.name}",
                tofile="current screen",
                lineterm="",
            )
        )
        msg = f"screen differs from {path.name} (FRAMEHALL_UPDATE_SNAPSHOTS=1 to accept):\n{diff}"
        raise AssertionError(msg)
