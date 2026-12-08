"""Read-only detection of the system FRAMEHALL is about to be installed on.

Entry point: :func:`collect_system_report` with a :class:`LocalHost` (this
machine) or a :class:`ReplayHost` (a recorded system).
"""

from framehall_installer.detect.host import Host, LocalHost, RecordingHost, ReplayHost
from framehall_installer.detect.report import (
    SystemReport,
    collect_system_report,
    format_report,
    to_jsonable,
)

__all__ = [
    "Host",
    "LocalHost",
    "RecordingHost",
    "ReplayHost",
    "SystemReport",
    "collect_system_report",
    "format_report",
    "to_jsonable",
]
