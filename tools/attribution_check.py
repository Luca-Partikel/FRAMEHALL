#!/usr/bin/env python3
"""Detect unsolicited AI attribution in commit messages, PR text and files.

FRAMEHALL keeps commits, pull requests and project files free of AI tool
attribution (co-author trailers, tool footers, session links, signatures),
and keeps AI assistant instruction and settings files out of the repository.
The rules and their rationale are documented in
docs/development/CLEAN_DEVELOPMENT_POLICY.md.

This script has no third-party dependencies so that git hooks and CI can run
it with any Python 3.11+ interpreter.

Usage:
    attribution_check.py message FILE         check a commit message file
    attribution_check.py text [--label L]     check text read from stdin
    attribution_check.py files [PATH ...]     check files on disk
    attribution_check.py files --stdin [-z]   read paths from stdin
    attribution_check.py staged               check files staged in the index
    attribution_check.py commits RANGE        check messages and identities of
                                              the commits in a git revision range

Exit status: 0 when clean, 1 when a violation was found, 2 on usage errors.
"""

from __future__ import annotations

import argparse
import fnmatch
import re
import subprocess
import sys
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

ALLOWLIST_FILE = ".attribution-allowlist"
MAX_FILE_BYTES = 5 * 1024 * 1024
BINARY_SNIFF_BYTES = 8192

# Names of AI tools, vendors and assistants. Used inside the rules below.
_AI_NAMES = (
    r"claude(?:[ -]code)?|anthropic|chatgpt|openai|gpt-?\d[\w.-]*|copilot|"
    r"gemini|codeium|windsurf|cursor\s+ai|tabnine|codewhisperer|"
    r"an?\s+ai(?:\s+(?:assistant|model|tool))?|(?:an?\s+)?llm|ai"
)

# Identities that must never author or commit to this repository. Names are
# matched exactly (a person may legitimately be called Claude); e-mail
# addresses are matched by domain.
_AI_IDENTITY_NAMES = frozenset(
    {"claude", "claude code", "anthropic", "copilot", "github copilot", "chatgpt", "openai"}
)
_AI_IDENTITY_EMAIL = re.compile(r"@(?:anthropic\.com|openai\.com)>?$", re.IGNORECASE)
_IDENT = re.compile(r"^(?P<name>.*?)\s*<(?P<email>[^>]*)>$")

# AI assistant instruction and settings files. They stay in the local clone
# (see .gitignore) and must never be committed, at any depth of the tree.
# Compared case-insensitively, as on the default macOS file system.
_ASSISTANT_CONFIG_DIRS = frozenset({".claude", ".cursor", ".gemini"})
_ASSISTANT_CONFIG_FILES = frozenset(
    {"claude.md", "claude.local.md", "agents.md", "gemini.md", ".cursorrules", ".windsurfrules"}
)
_ASSISTANT_CONFIG_PATHS = frozenset({".github/copilot-instructions.md"})


def is_assistant_config(rel_path: str) -> bool:
    """Return True when a repository path is an AI assistant configuration file."""
    rel = rel_path.replace("\\", "/").removeprefix("./").lower()
    parts = [part for part in rel.split("/") if part]
    if not parts:
        return False
    if rel in _ASSISTANT_CONFIG_PATHS:
        return True
    if any(part in _ASSISTANT_CONFIG_DIRS for part in parts[:-1]):
        return True
    name = parts[-1]
    return name in _ASSISTANT_CONFIG_FILES or name.startswith(".aider")


def is_ai_identity(ident: str) -> bool:
    """Return True when a ``Name <email>`` git identity belongs to an AI tool."""
    match = _IDENT.match(ident.strip())
    name, email = (match["name"], match["email"]) if match else (ident, "")
    if name.strip().lower() in _AI_IDENTITY_NAMES:
        return True
    return bool(_AI_IDENTITY_EMAIL.search(email.strip()))


@dataclass(frozen=True)
class Rule:
    rule_id: str
    description: str
    pattern: re.Pattern[str]
    # "message" covers commit messages and PR titles/bodies; "file" covers
    # tracked project files.
    scopes: frozenset[str]


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE | re.MULTILINE)


_BOTH = frozenset({"message", "file"})
_MESSAGE = frozenset({"message"})

RULES: tuple[Rule, ...] = (
    Rule(
        "ai-co-author",
        "AI co-author trailer",
        _rx(
            r"^\W*co-?authored-?by\s*:.*?(?:\b(?:" + _AI_NAMES + r")\b|"
            r"noreply@anthropic\.com)"
        ),
        _BOTH,
    ),
    Rule(
        "ai-trailer",
        "AI-related git trailer",
        _rx(
            r"^\W*(?:claude-session|ai-session|generated-by|assisted-by|"
            r"ai-assisted-by|ai-generated-by)\s*:"
        ),
        _BOTH,
    ),
    Rule(
        "ai-tool-footer",
        "AI tool footer or signature",
        _rx(
            r"(?<![a-z])(?:generated|created|written|authored|produced|made|built|"
            r"drafted)\s+(?:with|by|using|via)\s+\[?(?:the\s+)?(?:"
            + _AI_NAMES
            + r")\b"
        ),
        _BOTH,
    ),
    Rule(
        "ai-assisted-statement",
        "AI assistance statement",
        _rx(
            r"(?<![a-z])(?:assisted|powered|supported|co-?written)\s+by\s+\[?(?:the\s+)?(?:"
            + _AI_NAMES
            + r")\b"
        ),
        _BOTH,
    ),
    Rule(
        "ai-generated-label",
        "AI-generated / AI-assisted label",
        _rx(r"(?<![a-z])(?:ai|llm|claude|gpt)[- ](?:generated|assisted|authored|written)\b"),
        _BOTH,
    ),
    Rule(
        "robot-footer",
        "robot emoji tool footer",
        _rx("\U0001f916\\s*(?:generated|created|written|made|built)"),
        _BOTH,
    ),
    Rule(
        "claude-session-link",
        "Claude session or project link",
        _rx(r"\bclaude\.ai/(?:code|chat|share|project)\b"),
        _BOTH,
    ),
    Rule(
        "ai-promo-link",
        "AI tool promotional link",
        _rx(r"\b(?:www\.)?claude\.com/(?:claude-code|product)\b"),
        _BOTH,
    ),
    Rule(
        "attribution-marker",
        "machine-readable AI attribution marker",
        _rx(r"claude-projects-attribution|claude-attribution"),
        _BOTH,
    ),
)


@dataclass(frozen=True)
class Violation:
    location: str
    line: int
    rule: Rule
    excerpt: str

    def format(self) -> str:
        where = f"{self.location}:{self.line}" if self.line else self.location
        return f"{where}: [{self.rule.rule_id}] {self.rule.description}: {self.excerpt}"


def scan_text(text: str, location: str, scope: str) -> list[Violation]:
    """Return every rule match in ``text`` for the given scope."""
    violations: list[Violation] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for rule in RULES:
            if scope not in rule.scopes:
                continue
            match = rule.pattern.search(line)
            if match:
                excerpt = line.strip()
                if len(excerpt) > 160:
                    excerpt = excerpt[:157] + "..."
                violations.append(Violation(location, lineno, rule, excerpt))
    return violations


def clean_commit_message(raw: str, comment_char: str = "#") -> str:
    """Apply git's default message cleanup: drop comments and scissors."""
    kept: list[str] = []
    scissors = f"{comment_char} ------------------------ >8 ------------------------"
    for line in raw.splitlines():
        if line.startswith(scissors):
            break
        if line.startswith(comment_char):
            continue
        kept.append(line)
    return "\n".join(kept)


# ---------------------------------------------------------------- allowlist


def repo_root() -> Path:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        return Path(out)
    except (OSError, subprocess.CalledProcessError):
        return Path.cwd()


def load_allowlist(root: Path) -> list[str]:
    path = root / ALLOWLIST_FILE
    if not path.is_file():
        return []
    patterns: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        entry = raw.strip()
        if entry and not entry.startswith("#"):
            patterns.append(entry)
    return patterns


def is_allowlisted(rel_path: str, patterns: Sequence[str]) -> bool:
    rel = rel_path.replace("\\", "/").removeprefix("./")
    for pattern in patterns:
        if pattern.endswith("/**"):
            prefix = pattern[:-3]
            if rel == prefix or rel.startswith(prefix + "/"):
                return True
        if fnmatch.fnmatchcase(rel, pattern):
            return True
        if "/" not in pattern and fnmatch.fnmatchcase(rel.rsplit("/", 1)[-1], pattern):
            return True
    return False


def decode_if_text(data: bytes) -> str | None:
    if b"\x00" in data[:BINARY_SNIFF_BYTES]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


# ---------------------------------------------------------------- commands


ASSISTANT_CONFIG_RULE = Rule(
    "assistant-config-file",
    "AI assistant configuration file; keep it in the local clone only (.gitignore)",
    re.compile(r"(?!)"),
    frozenset({"file"}),
)


def _path_present(rel: str, root: Path, read: str) -> bool:
    if read == "index":
        proc = subprocess.run(["git", "cat-file", "-e", f":{rel}"], capture_output=True, check=False)
        return proc.returncode == 0
    path = Path(rel) if Path(rel).is_absolute() else root / rel
    return path.is_file() or path.is_symlink()


def check_files(paths: Iterable[str], root: Path, read: str = "disk") -> list[Violation]:
    """Scan project files. ``read`` is "disk" or "index" (staged content)."""
    allow = load_allowlist(root)
    violations: list[Violation] = []
    for rel in paths:
        if not rel:
            continue
        if is_assistant_config(rel) and _path_present(rel, root, read):
            violations.append(Violation(rel, 0, ASSISTANT_CONFIG_RULE, rel))
            continue
        if is_allowlisted(rel, allow):
            continue
        if read == "index":
            proc = subprocess.run(["git", "show", f":{rel}"], capture_output=True, check=False)
            if proc.returncode != 0:
                continue
            data = proc.stdout
        else:
            path = Path(rel) if Path(rel).is_absolute() else root / rel
            if not path.is_file():
                continue
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            data = path.read_bytes()
        if len(data) > MAX_FILE_BYTES:
            continue
        text = decode_if_text(data)
        if text is None:
            continue
        violations.extend(scan_text(text, rel, "file"))
    return violations


def staged_paths() -> list[str]:
    out = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR"],
        check=True,
        capture_output=True,
    ).stdout
    return [p.decode("utf-8", "surrogateescape") for p in out.split(b"\x00") if p]


def iter_commits(rev_range: str) -> Iterator[tuple[str, str, str, str]]:
    """Yield (sha, author, committer, message) for every commit in the range."""
    fmt = "%H%x1f%an <%ae>%x1f%cn <%ce>%x1f%B%x1e"
    out = subprocess.run(
        ["git", "log", f"--format={fmt}", rev_range],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    for record in out.split("\x1e"):
        record = record.strip("\n")
        if not record:
            continue
        sha, author, committer, message = record.split("\x1f", 3)
        yield sha, author, committer, message


def check_commits(rev_range: str, check_identity: bool) -> list[Violation]:
    identity_rule = Rule(
        "ai-identity",
        "AI tool used as git author or committer identity",
        _IDENT,
        _MESSAGE,
    )
    violations: list[Violation] = []
    for sha, author, committer, message in iter_commits(rev_range):
        location = f"commit {sha[:12]}"
        violations.extend(scan_text(message, location, "message"))
        if check_identity:
            for role, ident in (("author", author), ("committer", committer)):
                if is_ai_identity(ident):
                    violations.append(Violation(location, 0, identity_rule, f"{role} {ident}"))
    return violations


def report(violations: list[Violation], what: str) -> int:
    if not violations:
        return 0
    print(f"Unsolicited AI attribution or assistant files found in {what}:", file=sys.stderr)
    for violation in violations:
        print(f"  {violation.format()}", file=sys.stderr)
    print(
        "\nFRAMEHALL does not accept AI attribution in commits, pull requests or files,\n"
        "and AI assistant configuration stays in the local clone.\n"
        "Remove the findings above. Policy: docs/development/CLEAN_DEVELOPMENT_POLICY.md",
        file=sys.stderr,
    )
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p_msg = sub.add_parser("message", help="check a commit message file")
    p_msg.add_argument("file")
    p_msg.add_argument("--comment-char", default="#")

    p_text = sub.add_parser("text", help="check text from stdin")
    p_text.add_argument("--label", default="text")

    p_files = sub.add_parser("files", help="check files on disk")
    p_files.add_argument("paths", nargs="*")
    p_files.add_argument("--stdin", action="store_true", help="read paths from stdin")
    p_files.add_argument("-z", action="store_true", help="stdin paths are NUL-separated")

    sub.add_parser("staged", help="check staged file contents")

    p_commits = sub.add_parser("commits", help="check commits in a revision range")
    p_commits.add_argument("range")
    p_commits.add_argument(
        "--no-identity",
        action="store_true",
        help="skip the author/committer identity check",
    )

    args = parser.parse_args(argv)
    root = repo_root()

    if args.command == "message":
        raw = Path(args.file).read_text(encoding="utf-8", errors="replace")
        message = clean_commit_message(raw, args.comment_char)
        return report(scan_text(message, "commit message", "message"), "the commit message")

    if args.command == "text":
        text = sys.stdin.read()
        return report(scan_text(text, args.label, "message"), args.label)

    if args.command == "files":
        paths = list(args.paths)
        if args.stdin:
            data = sys.stdin.read()
            paths.extend(p for p in (data.split("\0") if args.z else data.splitlines()) if p)
        return report(check_files(paths, root), "project files")

    if args.command == "staged":
        return report(check_files(staged_paths(), root, read="index"), "staged files")

    if args.command == "commits":
        found = check_commits(args.range, check_identity=not args.no_identity)
        return report(found, f"commits {args.range}")

    parser.error(f"unknown command {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
