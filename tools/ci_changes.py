#!/usr/bin/env python3
"""Decide in CI whether a change touches a workflow's area, and summarise job results.

GitHub keeps a required check pending forever when a ``paths`` filter skips
its workflow. The module workflows therefore run for every pull request and
push, ask this script whether their area changed, and skip their jobs through
``if`` (a skipped job counts as passed). One result job per workflow is the
check that branch protection requires.

Usage:
    ci_changes.py detect [--output FILE] PATTERN...
        Reads the event from GITHUB_EVENT_NAME and GITHUB_EVENT_PATH (or
        --event-name and --event-path), compares HEAD with the right base and
        prints the decision. With --output (the job's $GITHUB_OUTPUT) it
        appends ``run=true`` or ``run=false``. A pattern is a path relative to
        the repository root, or a directory followed by ``/**``.

        Bases: a pull request compares with its base commit; a push to the
        default branch compares with the previous tip; a push to any other
        branch compares with the commit where it left the default branch
        (``<remote>/<default branch>``, so the checkout needs full history).
        A branch push and its pull request thus look at the same changes.
        Whenever the answer is uncertain (manual or scheduled run, unreadable
        event, a base that is not a full commit id or not in the checkout,
        git error) the decision is ``run=true``:
        running checks unnecessarily is safe, skipping them is not.

    ci_changes.py results
        Reads the ``needs`` context as JSON from the NEEDS_JSON environment
        variable and fails unless every job succeeded or was skipped.

Standard library only. Exit status: 0 on success, 1 when ``results`` finds a
failed or cancelled job, 2 on wrong usage.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

_NULL_SHA = re.compile(r"^0+$")
# SHA-1 or SHA-256 object ids, as GitHub writes them. Anything else never reaches git,
# so a value starting with "-" cannot be read as an option.
_FULL_SHA = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_ACCEPTED_RESULTS = ("success", "skipped")
_SHOWN_FILES = 20


def matches(path: str, pattern: str) -> bool:
    """Match like the simple forms of GitHub's ``paths`` filters: ``dir/**`` or an exact path."""
    if pattern.endswith("/**"):
        return path.startswith(pattern[: -len("**")])
    if "*" in pattern or "?" in pattern or "[" in pattern:
        msg = f"unsupported pattern {pattern!r}: use an exact path or 'directory/**'"
        raise ValueError(msg)
    return path == pattern


def _git(*args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603 - fixed program, arguments are refs and options
        ["git", *args],  # noqa: S607 - git from PATH, as in every CI step
        check=False,
        capture_output=True,
    )


def _commit(ref: str) -> str | None:
    result = _git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    if result.returncode != 0:
        return None
    return result.stdout.decode("ascii").strip()


def changed_files(base: str, head: str) -> list[str]:
    result = _git("diff", "--name-only", "-z", base, head)
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        msg = f"git diff failed: {detail}"
        raise RuntimeError(msg)
    names = result.stdout.decode("utf-8", "surrogateescape").split("\0")
    return [name for name in names if name]


def _field(payload: Mapping[str, Any], *keys: str) -> str:
    value: Any = payload
    for key in keys:
        value = value.get(key) if isinstance(value, Mapping) else None
    return value if isinstance(value, str) else ""


def comparison_base(
    event_name: str, payload: Mapping[str, Any], remote: str, head: str
) -> tuple[str | None, str]:
    """Return (base commit or None when the change cannot be determined, description)."""
    if event_name == "pull_request":
        base = _field(payload, "pull_request", "base", "sha")
        if not _FULL_SHA.match(base):
            return None, "the pull request has no valid base commit id"
        return base, f"pull request base {base}"
    if event_name != "push":
        return None, f"event {event_name!r} has no change set"

    default = _field(payload, "repository", "default_branch")
    ref = _field(payload, "ref")
    if not default:
        return None, "the push event names no default branch"
    if ref == f"refs/heads/{default}":
        before = _field(payload, "before")
        if not before or _NULL_SHA.match(before):
            return None, f"first push to {default}"
        if not _FULL_SHA.match(before):
            return None, f"the push to {default} has no valid previous commit id"
        return before, f"previous tip of {default} {before}"

    tracking = f"{remote}/{default}"
    if _commit(tracking) is None:
        return None, f"{tracking} is not available (shallow checkout?)"
    result = _git("merge-base", tracking, head)
    if result.returncode != 0:
        return None, f"no common history with {tracking}"
    base = result.stdout.decode("ascii", "replace").strip()
    if not _FULL_SHA.match(base):
        return None, f"unexpected merge base from git for {tracking}"
    return base, f"{ref} left {default} at {base}"


def decide(
    event_name: str,
    payload: Mapping[str, Any],
    patterns: Sequence[str],
    *,
    remote: str = "origin",
    head: str = "HEAD",
) -> tuple[bool, str]:
    """Return (run, reason)."""
    for pattern in patterns:
        matches("", pattern)  # rejects unsupported patterns before anything else
    base, description = comparison_base(event_name, payload, remote, head)
    if base is None:
        return True, f"{description}: running"
    if _commit(base) is None:
        return True, f"{description}: commit not available, running"
    try:
        files = changed_files(base, head)
    except RuntimeError as exc:
        return True, f"{description}: {exc}, running"
    hits = [path for path in files if any(matches(path, pattern) for pattern in patterns)]
    if hits:
        shown = ", ".join(hits[:_SHOWN_FILES]) + (" ..." if len(hits) > _SHOWN_FILES else "")
        return True, f"{description}: {len(hits)} of {len(files)} changed files in scope: {shown}"
    return False, f"{description}: none of {len(files)} changed files in scope, skipping"


def load_payload(path: str | None) -> dict[str, Any] | None:
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def failed_jobs(needs: Mapping[str, Mapping[str, object]]) -> list[str]:
    return sorted(
        f"{job}={info.get('result')}"
        for job, info in needs.items()
        if info.get("result") not in _ACCEPTED_RESULTS
    )


def _detect(args: argparse.Namespace) -> int:
    payload = load_payload(args.event_path)
    try:
        if payload is None:
            for pattern in args.patterns:
                matches("", pattern)
            run, reason = True, "event payload not readable: running"
        else:
            run, reason = decide(args.event_name or "", payload, args.patterns, remote=args.remote)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(reason)
    print(f"run={'true' if run else 'false'}")
    if args.output:
        with open(args.output, "a", encoding="utf-8") as handle:
            handle.write(f"run={'true' if run else 'false'}\n")
    return 0


def _results() -> int:
    raw = os.environ.get("NEEDS_JSON")
    if not raw:
        print("error: NEEDS_JSON is not set", file=sys.stderr)
        return 2
    needs = json.loads(raw)
    for job, info in sorted(needs.items()):
        print(f"{job}: {info.get('result')}")
    failed = failed_jobs(needs)
    if failed:
        print(f"not passed: {', '.join(failed)}", file=sys.stderr)
        return 1
    print("every job passed or was skipped")
    return 0


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    sub = parser.add_subparsers(dest="command", required=True)
    detect = sub.add_parser("detect", help="decide whether the area changed")
    detect.add_argument("--event-name", default=os.environ.get("GITHUB_EVENT_NAME"))
    detect.add_argument("--event-path", default=os.environ.get("GITHUB_EVENT_PATH"))
    detect.add_argument("--remote", default="origin")
    detect.add_argument("--output", help="file to append run=true|false to ($GITHUB_OUTPUT)")
    detect.add_argument("patterns", nargs="+")
    sub.add_parser("results", help="fail unless every needed job succeeded or was skipped")
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.command == "detect":
        return _detect(args)
    return _results()


if __name__ == "__main__":
    sys.exit(main())
