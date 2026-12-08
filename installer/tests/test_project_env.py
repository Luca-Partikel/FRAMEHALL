"""The .env the installer writes: its own settings and the administrator's lines."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from framehall_installer.plan.plan import MANAGED_ENV_VARIABLES, Plan, build_plan, env_values
from framehall_installer.plan.project import (
    KEPT_ENV_HEADER,
    check_bundle,
    env_content,
    env_variables,
    kept_env_lines,
    project_content,
    search_lookups_note,
)
from framehall_installer.plan.settings import AccessMode, InstallSettings
from tests.tui_support import fixture_report

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def _plan(root: Path) -> Plan:
    report, _ = fixture_report()
    return build_plan(replace(InstallSettings(), data_root=str(root)), report)


def _write_env(root: Path, text: str) -> None:
    compose = root / "config/compose"
    compose.mkdir(parents=True)
    (compose / ".env").write_text(text, encoding="utf-8")


@pytest.mark.parametrize(
    "settings",
    [
        InstallSettings(),
        InstallSettings(media_root="/mnt/media"),
        InstallSettings(access=AccessMode.DIRECT, trusted_proxies=("10.0.0.2",)),
    ],
)
def test_every_variable_the_installer_writes_is_managed(settings: InstallSettings) -> None:
    report, _ = fixture_report()
    assert {name for name, _ in env_values(settings, report)} <= MANAGED_ENV_VARIABLES


def test_lines_the_installer_does_not_write_are_kept() -> None:
    current = "\n".join(
        (
            "# Written by the FRAMEHALL installer.",
            "FRAMEHALL_IMAGE='framehall-core:old'",
            "FRAMEHALL_SEARCH_LOOKUPS=false",
            "FRAMEHALL_METADATA_PROVIDERS=tvmaze",
            "#FRAMEHALL_DOWNLOADER_MEMORY_LIMIT=3g",
            "FRAMEHALL_DOWNLOADER_MEMORY_LIMIT='3g'",
            "not an assignment",
            "FRAMEHALL_CORE_PORT='8081'",  # managed, even in another access mode
            "",
        )
    )
    assert kept_env_lines(current) == [
        "FRAMEHALL_SEARCH_LOOKUPS=false",
        "FRAMEHALL_METADATA_PROVIDERS=tvmaze",
        "FRAMEHALL_DOWNLOADER_MEMORY_LIMIT='3g'",
    ]


def test_a_new_env_keeps_the_administrators_lines_once(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    assert env_content(plan) == plan.env_file
    _write_env(tmp_path, "FRAMEHALL_IMAGE='old'\nFRAMEHALL_SEARCH_LOOKUPS=false\n")
    content = env_content(plan)
    kept = f"\n{KEPT_ENV_HEADER}\nFRAMEHALL_SEARCH_LOOKUPS=false\n"
    assert content == f"{plan.env_file.rstrip()}\n{kept}"
    # Written again, the .env stays the same: an update sees nothing to change.
    (tmp_path / "config/compose/.env").write_text(content, encoding="utf-8")
    assert env_content(plan) == content
    files = project_content(plan, check_bundle(str(DEPLOY)))
    assert files[".env"] == content.encode()


def test_env_variables_read_quotes_and_the_last_assignment() -> None:
    text = "A='one'\nB=\"two\"\nC=three\n# D=four\nC=five\nE=''\n"
    assert env_variables(text) == {"A": "one", "B": "two", "C": "five", "E": ""}


@pytest.mark.parametrize(
    ("lines", "shown"),
    [
        ("", True),
        ("FRAMEHALL_SEARCH_LOOKUPS=true\n", True),
        ("FRAMEHALL_SEARCH_LOOKUPS=false\n", False),
        ("FRAMEHALL_SEARCH_LOOKUPS='False'\n", False),
        ("FRAMEHALL_SEARCH_LOOKUPS=0\n", False),
        ("FRAMEHALL_METADATA_PROVIDERS=\n", False),
        ("FRAMEHALL_METADATA_PROVIDERS=tvmaze\n", True),
    ],
)
def test_the_search_note_appears_while_lookups_and_providers_are_on(
    lines: str, shown: bool
) -> None:
    note = search_lookups_note(f"FRAMEHALL_IMAGE='x'\n{lines}", "/srv/framehall")
    if not shown:
        assert note is None
        return
    assert note == (
        "Search: words typed into a search with suggestions may be looked up at TMDB and "
        "TVmaze. To keep searches on this server, set FRAMEHALL_SEARCH_LOOKUPS=false in "
        "/srv/framehall/config/compose/.env and run 'docker compose up -d' in that directory."
    )
