"""Installation settings, checks, plan and runners (WP-I5).

Plain Python without user interface code; the Textual app in
``framehall_installer.tui`` only renders this state and collects choices.
"""

from framehall_installer.plan.checks import (
    Finding,
    Severity,
    Topic,
    check_settings,
    check_system,
    has_errors,
)
from framehall_installer.plan.plan import Plan, Step, StepKind, build_plan, render_env
from framehall_installer.plan.runner import EventKind, PreviewRunner, RunEvent, Runner
from framehall_installer.plan.settings import (
    AccessMode,
    InstallMode,
    InstallSettings,
    TlsIssuer,
    default_settings,
)

__all__ = [
    "AccessMode",
    "EventKind",
    "Finding",
    "InstallMode",
    "InstallSettings",
    "Plan",
    "PreviewRunner",
    "RunEvent",
    "Runner",
    "Severity",
    "Step",
    "StepKind",
    "TlsIssuer",
    "Topic",
    "build_plan",
    "check_settings",
    "check_system",
    "default_settings",
    "has_errors",
    "render_env",
]
