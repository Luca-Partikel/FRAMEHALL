#!/usr/bin/env python3
"""Block high-confidence secrets from being committed.

This is a fast, dependency-free pre-commit guard for the most common
credential formats. It is not a replacement for a full scanner in CI; it
exists so that an obvious key never reaches a commit in the first place.

Usage:
    secret_check.py staged          check files staged in the index
    secret_check.py files PATH ...  check files on disk

Exit status: 0 when clean, 1 when a likely secret was found.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

MAX_FILE_BYTES = 5 * 1024 * 1024

# (rule id, description, pattern). Patterns target formats with a fixed,
# recognisable structure to keep false positives near zero.
RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("private-key", "private key block", re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----")),
    ("github-token", "GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,})\b")),
    ("aws-access-key", "AWS access key id", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("slack-token", "Slack token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b")),
    ("anthropic-key", "Anthropic API key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("openai-key", "OpenAI API key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{32,}\b")),
    ("google-api-key", "Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("stripe-key", "Stripe secret key", re.compile(r"\b(?:sk|rk)_live_[0-9A-Za-z]{20,}\b")),
)

# Files that legitimately contain key-like test material.
SKIP_SUFFIXES = (".lock",)


def staged_paths() -> list[str]:
    out = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR"],
        check=True,
        capture_output=True,
    ).stdout
    return [p.decode("utf-8", "surrogateescape") for p in out.split(b"\x00") if p]


def read_blob(path: str, from_index: bool) -> bytes | None:
    if from_index:
        proc = subprocess.run(["git", "show", f":{path}"], capture_output=True, check=False)
        return proc.stdout if proc.returncode == 0 else None
    file = Path(path)
    if not file.is_file() or file.stat().st_size > MAX_FILE_BYTES:
        return None
    return file.read_bytes()


def scan(paths: Iterable[str], from_index: bool) -> list[str]:
    findings: list[str] = []
    for path in paths:
        if path.endswith(SKIP_SUFFIXES):
            continue
        data = read_blob(path, from_index)
        if data is None or len(data) > MAX_FILE_BYTES or b"\x00" in data[:8192]:
            continue
        text = data.decode("utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), start=1):
            for rule_id, description, pattern in RULES:
                if pattern.search(line):
                    findings.append(f"{path}:{lineno}: [{rule_id}] {description}")
    return findings


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Block high-confidence secrets.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("staged")
    p_files = sub.add_parser("files")
    p_files.add_argument("paths", nargs="+")
    args = parser.parse_args(argv)

    if args.command == "staged":
        findings = scan(staged_paths(), from_index=True)
    else:
        findings = scan(args.paths, from_index=False)

    if findings:
        print("Possible secrets found:", file=sys.stderr)
        for finding in findings:
            print(f"  {finding}", file=sys.stderr)
        print(
            "\nRemove the secret and rotate it if it was ever real. Store secrets in\n"
            "environment variables or secret files outside the repository.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
