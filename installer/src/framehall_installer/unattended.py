"""Installation without the terminal UI: ``framehall-installer install --yes``.

The settings come from the command line on top of the same defaults the
interactive installer proposes, or from the state file with ``--resume``.
The run prints the findings and the plan, stops on any error finding, and
then shows the same progress events the interactive installer shows. It
needs no third-party packages.

Its output often ends up in logs (cloud-init, configuration management, CI),
so it names the file that holds Core's one-time setup token instead of
printing the token, unless ``--show-setup-token`` asks for it.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import TextIO

from framehall_installer.detect.report import SystemReport
from framehall_installer.plan.checks import (
    Finding,
    Measure,
    Ownership,
    Severity,
    check_settings,
    check_system,
    has_errors,
)
from framehall_installer.plan.plan import Plan, build_plan
from framehall_installer.plan.runner import EventKind, Outcome, RunEvent, Runner
from framehall_installer.plan.settings import InstallSettings

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_BLOCKED = 3

_MARKS = {Severity.ERROR: "✗", Severity.WARNING: "!", Severity.NOTE: "i"}


def format_findings(findings: tuple[Finding, ...]) -> list[str]:
    if not findings:
        return ["  ✓ No problems found."]
    lines = []
    for finding in findings:
        lines.append(f"  {_MARKS[finding.severity]} {finding.message}")
        if finding.hint:
            lines.append(f"    {finding.hint}")
    return lines


def format_plan(plan: Plan) -> list[str]:
    lines = []
    for index, step in enumerate(plan.steps, start=1):
        lines.append(f"  {index}. {step.title}")
        lines.extend(f"     - {detail}" for detail in step.details)
    return lines


def format_outcome(outcome: Outcome, *, show_setup_token: bool = False) -> list[str]:
    lines = ["Open FRAMEHALL at:"]
    lines.extend(f"  {url}" for url in outcome.access_urls)
    if outcome.setup_token and show_setup_token:
        lines += [
            "",
            f"Setup token: {outcome.setup_token}",
            "  Enter it on the setup page to create the first administrator. It works",
            f"  once; until then it is also in {outcome.setup_token_file} (root only).",
        ]
    elif outcome.setup_token:
        lines += [
            "",
            f"Setup token: in {outcome.setup_token_file} (root only)",
            f"  Show it with: sudo cat {outcome.setup_token_file}",
            "  Enter it on the setup page to create the first administrator. It works once.",
        ]
    if outcome.notes:
        lines.append("")
        lines.extend(f"Note: {note}" for note in outcome.notes)
    return lines


def run_unattended(
    *,
    report: SystemReport,
    settings: InstallSettings,
    measure: Measure,
    runner: Runner,
    resuming: bool = False,
    reuse_data: bool = False,
    ownership: Ownership | None = None,
    show_setup_token: bool = False,
    tmdb_key: str | None = None,
    out: TextIO | None = None,
) -> int:
    stream = out or sys.stdout

    def say(line: str = "") -> None:
        print(line, file=stream, flush=True)

    findings = (
        *check_system(report, resuming=resuming, reuse_data=reuse_data),
        *check_settings(settings, report, measure, resuming=resuming, ownership=ownership),
    )
    say("Findings:")
    for line in format_findings(findings):
        say(line)
    plan = build_plan(settings, report, tmdb_key=tmdb_key)
    say()
    say("Plan:")
    for line in format_plan(plan):
        say(line)
    say()
    if has_errors(findings):
        say("Not installing: fix the problems marked ✗ and run the installer again.")
        return EXIT_BLOCKED

    result: list[RunEvent] = []
    emit: Callable[[RunEvent], None] = event_printer(say, result)
    runner.run(plan, emit, lambda: False)
    final = result[-1] if result else None
    if final is None or final.kind is not EventKind.FINISHED:
        return EXIT_FAILED
    if final.outcome is not None:
        say()
        for line in format_outcome(final.outcome, show_setup_token=show_setup_token):
            say(line)
    return EXIT_OK


def event_printer(say: Callable[[str], None], result: list[RunEvent]) -> Callable[[RunEvent], None]:
    def emit(event: RunEvent) -> None:
        if event.kind is EventKind.STEP_STARTED and event.step is not None:
            say(f"==> {event.step + 1}. {event.message}")
        elif event.kind is EventKind.LOG:
            say(f"    {event.message}")
        elif event.kind is EventKind.STEP_FINISHED:
            return
        else:
            say(event.message)
            result.append(event)

    return emit
