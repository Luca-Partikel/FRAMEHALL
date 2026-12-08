"""Hardening rules for the GitHub Actions workflows (WP-SEC2).

CI runs with a token that can read the repository and, in some jobs, write
security results. These checks keep every workflow, including future ones
from other workstreams, within the rules in ``docs/security/SECURITY_CI.md``:

- third-party actions are pinned to a full commit SHA (a moved tag cannot
  swap the code, threat model SUP-02);
- no ``pull_request_target`` or ``workflow_run`` triggers, which run with
  write access on code or data from forks;
- the default token permissions are declared at the top level and read-only;
- checkouts do not leave the token in ``.git/config``;
- untrusted event text (titles, bodies, branch names, commit messages) is
  only read through environment variables, never expanded into a script
  (threat model SUP-03).

The checks read the YAML as text, line by line. That is enough for the
layout the repository uses and needs no YAML library.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
WORKFLOW_DIR = REPO_ROOT / ".github" / "workflows"
WORKFLOWS = sorted([*WORKFLOW_DIR.glob("*.yml"), *WORKFLOW_DIR.glob("*.yaml")])

USES = re.compile(r"^\s*(?:-\s+)?uses:\s*['\"]?([^'\"\s#]+)")
PINNED_ACTION = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$")
PINNED_IMAGE = re.compile(r"^docker://[^@\s]+@sha256:[0-9a-f]{64}$")
# As a trigger in any form; "github.event.workflow_run" expressions are not triggers.
FORBIDDEN_TRIGGERS = re.compile(r"(?<![.\w])(pull_request_target|workflow_run)\b")
WRITE_PERMISSION = re.compile(r"\bwrite(-all)?\b")
ENV_ASSIGNMENT = re.compile(r"^\s+[A-Z][A-Z0-9_]*:\s*\$\{\{[^}]*\}\}\s*$")
# Event fields that anyone who can open a pull request or issue controls.
UNTRUSTED_CONTEXTS = re.compile(
    r"github\.head_ref"
    r"|github\.event\.(?:pull_request|issue|comment|review|review_comment|discussion"
    r"|discussion_comment)\.(?:title|body)"
    r"|github\.event\.pull_request\.head\.(?:ref|label)"
    r"|github\.event\.(?:head_commit|commits)"
    r"|github\.event\.workflow_run\.head_branch"
)


def _lines(path: Path) -> list[str]:
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _without_comment(line: str) -> str:
    return line.split(" #", 1)[0] if not line.lstrip().startswith("#") else ""


def _top_level_block(lines: list[str], key: str) -> list[str] | None:
    """Lines of a top-level mapping entry (``key:`` at column 0), or ``None``."""
    for index, line in enumerate(lines):
        if line.startswith(f"{key}:"):
            block = [line]
            for following in lines[index + 1 :]:
                if not following.startswith((" ", "#")):
                    break
                block.append(following)
            return block
    return None


def _ids() -> list[str]:
    return [path.name for path in WORKFLOWS]


def test_workflows_are_found() -> None:
    assert {"ci-core.yml", "repo-policy.yml", "security.yml"} <= {p.name for p in WORKFLOWS}


@pytest.mark.parametrize("path", WORKFLOWS, ids=_ids())
def test_actions_are_pinned_to_commit_shas(path: Path) -> None:
    unpinned = []
    for line in _lines(path):
        match = USES.match(_without_comment(line))
        if match is None:
            continue
        target = match.group(1)
        if target.startswith("./") or PINNED_ACTION.match(target) or PINNED_IMAGE.match(target):
            continue
        unpinned.append(target)
    assert not unpinned, f"actions not pinned to a full commit SHA: {unpinned}"


@pytest.mark.parametrize("path", WORKFLOWS, ids=_ids())
def test_no_privileged_triggers(path: Path) -> None:
    found = [
        line.strip() for line in _lines(path) if FORBIDDEN_TRIGGERS.search(_without_comment(line))
    ]
    assert not found, f"pull_request_target and workflow_run are not allowed: {found}"


@pytest.mark.parametrize("path", WORKFLOWS, ids=_ids())
def test_default_permissions_are_read_only(path: Path) -> None:
    block = _top_level_block(_lines(path), "permissions")
    assert block is not None, "declare top-level permissions (for example contents: read)"
    granted = [line.strip() for line in block if WRITE_PERMISSION.search(_without_comment(line))]
    assert not granted, f"top-level permissions must be read-only; grant writes per job: {granted}"


@pytest.mark.parametrize("path", WORKFLOWS, ids=_ids())
def test_checkout_does_not_persist_credentials(path: Path) -> None:
    lines = [_without_comment(line) for line in _lines(path)]
    checkouts = sum(1 for line in lines if re.search(r"uses:\s*actions/checkout@", line))
    disabled = sum(1 for line in lines if re.search(r"persist-credentials:\s*false\b", line))
    assert checkouts == disabled, "every actions/checkout step needs persist-credentials: false"


@pytest.mark.parametrize("path", WORKFLOWS, ids=_ids())
def test_untrusted_event_text_only_in_environment_variables(path: Path) -> None:
    unsafe = [
        line.strip()
        for line in _lines(path)
        if "${{" in line
        and UNTRUSTED_CONTEXTS.search(line)
        and not ENV_ASSIGNMENT.match(_without_comment(line))
    ]
    assert not unsafe, f"pass untrusted event text through env variables instead: {unsafe}"


@pytest.mark.parametrize(
    ("line", "unsafe"),
    [
        ("          PR_TITLE: ${{ github.event.pull_request.title }}", False),
        ("        run: echo ${{ github.event.pull_request.title }}", True),
        ("          script: core.info('${{ github.head_ref }}')", True),
        ("          BRANCH: ${{ github.head_ref }}", False),
        ("        run: echo ${{ github.event.pull_request.number }}", False),
    ],
)
def test_untrusted_context_detection(line: str, unsafe: bool) -> None:
    flagged = bool(UNTRUSTED_CONTEXTS.search(line)) and not ENV_ASSIGNMENT.match(line)
    assert flagged is unsafe


@pytest.mark.parametrize(
    ("line", "forbidden"),
    [
        ("  pull_request_target:", True),
        ("on: [push, pull_request_target]", True),
        ("on: workflow_run", True),
        ("  pull_request:", False),
        ("        BRANCH: ${{ github.event.workflow_run.head_branch }}", False),
    ],
)
def test_trigger_detection(line: str, forbidden: bool) -> None:
    assert bool(FORBIDDEN_TRIGGERS.search(line)) is forbidden


@pytest.mark.parametrize(
    ("line", "pinned"),
    [
        ("      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1", True),
        ("      - uses: actions/checkout@v7", False),
        ("        uses: github/codeql-action/init@915412ff23e8b7659517e607487dbeae018f2934", True),
        ("        uses: some/action@main", False),
        ("        uses: ./.github/actions/local", True),
    ],
)
def test_pin_detection(line: str, pinned: bool) -> None:
    match = USES.match(line)
    assert match is not None
    target = match.group(1)
    is_pinned = target.startswith("./") or bool(PINNED_ACTION.match(target))
    assert is_pinned is pinned
