"""Small display helpers shared by the screens."""

from __future__ import annotations

from collections.abc import Iterable

from rich.table import Table
from rich.text import Text
from textual.widgets import Static

from framehall_installer.detect.report import SystemReport
from framehall_installer.detect.storage import PathSpace
from framehall_installer.plan.checks import Finding, Severity

_MARKS = {
    Severity.ERROR: ("✗", "bold red"),
    Severity.WARNING: ("!", "bold yellow"),
    Severity.NOTE: ("i", "bold cyan"),
}
_ORDER = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.NOTE: 2}


def size_text(value: int | None) -> str:
    if value is None:
        return "unknown"
    amount = float(value)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if amount < 1024:
            return f"{int(amount)} B" if unit == "B" else f"{amount:.1f} {unit}"
        amount /= 1024
    return f"{amount:.1f} TiB"


def findings_table(findings: Iterable[Finding], *, empty: str = "No problems found.") -> Table:
    """Errors first, then warnings and notes, each with its fix below it."""
    table = Table.grid(padding=(0, 1))
    table.add_column(width=1)
    table.add_column(ratio=1)
    ordered = sorted(findings, key=lambda item: _ORDER[item.severity])
    if not ordered:
        table.add_row(Text("✓", style="bold green"), empty)
        return table
    for finding in ordered:
        mark, style = _MARKS[finding.severity]
        body = Text(finding.message)
        if finding.hint:
            body.append(f"\n{finding.hint}", style="dim")
        table.add_row(Text(mark, style=style), body)
    return table


class FindingsView(Static):
    """A list of findings that the screen replaces when the settings change."""

    def show(self, findings: Iterable[Finding], *, empty: str = "No problems found.") -> None:
        self.update(findings_table(findings, empty=empty))


def system_line(report: SystemReport) -> str:
    """One line about the machine for the start screen."""
    parts: list[str] = []
    system = report.operating_system
    if system is not None:
        parts.append(system.pretty_name or system.id or "unknown system")
        if system.architecture:
            parts.append(system.architecture)
    if report.cpu is not None:
        parts.append(f"{report.cpu.logical_cpus} CPU threads")
    if report.memory is not None:
        parts.append(f"{size_text(report.memory.total_bytes)} memory")
    return ", ".join(parts) or "System details unavailable"


def space_line(space: PathSpace | None, path: str) -> str:
    if space is None:
        return f"Free space for {path or '(empty)'}: unknown"
    where = space.measured_at
    if space.mount is not None:
        where = f"{space.mount.target} ({space.mount.fstype})"
    exists = "" if space.measured_at == path.rstrip("/") or path == "/" else ", not created yet"
    return f"{size_text(space.usage.free_bytes)} free on {where}{exists}"
