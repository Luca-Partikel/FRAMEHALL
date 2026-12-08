"""License check for the packages that ship with FRAMEHALL Core (WP-SEC2).

FRAMEHALL is licensed under the AGPL-3.0 (ADR-0013). Every distribution in the
runtime dependency closure of ``framehall`` must carry a license that can be
combined with it. Development tools (pytest, mypy, ruff) are not distributed
and are not checked.

Licenses are read from the installed metadata: the SPDX ``License-Expression``
field first, then the legacy ``License`` field, then unambiguous trove
classifiers. A package whose license cannot be determined, or whose license
is not on the allowlist, fails this test until Security has reviewed it and
recorded the decision in ``REVIEWED``. Policy: ``docs/security/SECURITY_CI.md``.
"""

from __future__ import annotations

import importlib.metadata as metadata
import re
from collections.abc import Sequence

import pytest
from packaging.markers import Marker
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT_DISTRIBUTION = "framehall"

# SPDX identifiers that may be combined with AGPL-3.0 in Core.
ALLOWED = frozenset(
    {
        "0BSD",
        "AGPL-3.0-only",
        "AGPL-3.0-or-later",
        "Apache-2.0",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "BSL-1.0",
        "CC0-1.0",
        "GPL-3.0-or-later",
        "HPND",
        "ISC",
        "LGPL-2.1-or-later",
        "LGPL-3.0-only",
        "LGPL-3.0-or-later",
        "MIT",
        "MIT-0",
        "MIT-CMU",
        "MPL-2.0",
        "PSF-2.0",
        "Python-2.0",
        "Unlicense",
        "Zlib",
    }
)

# Reviewed packages whose metadata is missing or ambiguous:
# canonical name -> (SPDX expression established by review, reason and date).
REVIEWED: dict[str, tuple[str, str]] = {}

# Exact legacy ``License`` field values (case-insensitive) -> SPDX expression.
LEGACY_NAMES = {
    "apache 2.0": "Apache-2.0",
    "apache license 2.0": "Apache-2.0",
    "apache license, version 2.0": "Apache-2.0",
    "apache software license 2.0": "Apache-2.0",
    "bsd 2-clause": "BSD-2-Clause",
    "bsd 3-clause": "BSD-3-Clause",
    "isc license": "ISC",
    "mit license": "MIT",
    "the mit license": "MIT",
    "the unlicense": "Unlicense",
}

# Trove classifiers that name exactly one license. "BSD License" and
# "Apache Software License" do not say which version and are left out.
CLASSIFIERS = {
    "License :: CC0 1.0 Universal (CC0 1.0) Public Domain Dedication": "CC0-1.0",
    "License :: OSI Approved :: GNU Lesser General Public License v3 or later (LGPLv3+)": (
        "LGPL-3.0-or-later"
    ),
    "License :: OSI Approved :: ISC License (ISCL)": "ISC",
    "License :: OSI Approved :: MIT License": "MIT",
    "License :: OSI Approved :: MIT No Attribution License (MIT-0)": "MIT-0",
    "License :: OSI Approved :: Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
    "License :: OSI Approved :: Python Software Foundation License": "PSF-2.0",
    "License :: OSI Approved :: The Unlicense (Unlicense)": "Unlicense",
    "License :: OSI Approved :: zlib/libpng License": "Zlib",
}

_TOKEN = re.compile(r"\s*(\(|\)|[A-Za-z0-9][A-Za-z0-9.+:-]*)")
_OPERATORS = {"AND", "OR", "WITH"}


def _tokenize(expression: str) -> list[str]:
    symbols: list[str] = []
    position = 0
    stripped = expression.strip()
    while position < len(stripped):
        match = _TOKEN.match(stripped, position)
        if match is None:
            msg = f"unexpected character in license expression: {expression!r}"
            raise ValueError(msg)
        symbol = match.group(1)
        symbols.append(symbol.upper() if symbol.upper() in _OPERATORS else symbol)
        position = match.end()
    if not symbols:
        msg = "empty license expression"
        raise ValueError(msg)
    return symbols


class _Parser:
    """Recursive descent over ``or := and (OR and)*``, ``and := term (AND term)*``."""

    def __init__(self, symbols: Sequence[str], allowed: frozenset[str]) -> None:
        self.symbols = symbols
        self.allowed = allowed
        self.position = 0

    def parse(self) -> bool:
        result = self._or()
        if self.position != len(self.symbols):
            msg = f"unexpected symbol {self.symbols[self.position]!r}"
            raise ValueError(msg)
        return result

    def _peek(self) -> str | None:
        return self.symbols[self.position] if self.position < len(self.symbols) else None

    def _next(self) -> str:
        symbol = self._peek()
        if symbol is None:
            msg = "license expression ends early"
            raise ValueError(msg)
        self.position += 1
        return symbol

    def _or(self) -> bool:
        results = [self._and()]
        while self._peek() == "OR":
            self._next()
            results.append(self._and())
        return any(results)

    def _and(self) -> bool:
        results = [self._term()]
        while self._peek() == "AND":
            self._next()
            results.append(self._term())
        return all(results)

    def _term(self) -> bool:
        symbol = self._next()
        if symbol == "(":
            result = self._or()
            if self._next() != ")":
                msg = "missing closing parenthesis"
                raise ValueError(msg)
            return result
        if symbol in _OPERATORS or symbol == ")":
            msg = f"unexpected symbol {symbol!r}"
            raise ValueError(msg)
        if self._peek() == "WITH":
            # An exception only adds permissions to the license it modifies.
            self._next()
            exception = self._next()
            if exception in _OPERATORS or exception in "()":
                msg = f"unexpected symbol {exception!r}"
                raise ValueError(msg)
        return symbol in self.allowed


def is_allowed(expression: str, allowed: frozenset[str] = ALLOWED) -> bool:
    """Whether an SPDX license expression is acceptable; ``ValueError`` if malformed."""
    return _Parser(_tokenize(expression), allowed).parse()


def license_from_metadata(
    expression: str | None, legacy: str | None, classifiers: Sequence[str]
) -> str | None:
    """The SPDX expression declared by a package, or ``None`` if it is not clear."""
    if expression and expression.strip():
        return expression.strip()
    if legacy and legacy.strip() and "\n" not in legacy.strip():
        value = legacy.strip()
        if value.casefold() in LEGACY_NAMES:
            return LEGACY_NAMES[value.casefold()]
        try:
            symbols = _tokenize(value)
        except ValueError:
            symbols = []
        identifiers = [
            symbol for symbol in symbols if symbol not in _OPERATORS and symbol not in "()"
        ]
        if identifiers and all(identifier in ALLOWED for identifier in identifiers):
            return value
    licenses = sorted({CLASSIFIERS[c] for c in classifiers if c in CLASSIFIERS})
    if licenses:
        # Several license classifiers on one package conventionally mean a choice.
        return " OR ".join(licenses)
    return None


def runtime_closure(root: str = ROOT_DISTRIBUTION) -> dict[str, metadata.Distribution]:
    """Installed distributions needed at runtime by ``root``, keyed by canonical name."""
    found: dict[str, metadata.Distribution] = {}
    extras_seen: dict[str, frozenset[str]] = {}
    pending: list[tuple[str, frozenset[str]]] = [(root, frozenset())]
    while pending:
        name, extras = pending.pop()
        key = canonicalize_name(name)
        previous = extras_seen.get(key)
        if previous is not None and extras <= previous:
            continue
        extras_seen[key] = (previous or frozenset()) | extras
        distribution = metadata.distribution(name)
        found[key] = distribution
        for line in distribution.requires or []:
            requirement = Requirement(line)
            if requirement.marker is not None and not _marker_applies(requirement.marker, extras):
                continue
            pending.append((requirement.name, frozenset(requirement.extras)))
    return found


def _marker_applies(marker: Marker, extras: frozenset[str]) -> bool:
    return any(marker.evaluate({"extra": extra}) for extra in (extras or {""}))


def _problems() -> list[str]:
    problems: list[str] = []
    for key, distribution in sorted(runtime_closure().items()):
        if key == ROOT_DISTRIBUTION:
            continue
        label = f"{key} {distribution.version}"
        if key in REVIEWED:
            expression: str | None = REVIEWED[key][0]
        else:
            meta = distribution.metadata
            expression = license_from_metadata(
                meta.get("License-Expression"),
                meta.get("License"),
                meta.get_all("Classifier") or [],
            )
        if expression is None:
            problems.append(f"{label}: license not declared clearly; review and add to REVIEWED")
            continue
        try:
            allowed = is_allowed(expression)
        except ValueError as exc:
            problems.append(f"{label}: unreadable license expression {expression!r} ({exc})")
            continue
        if not allowed:
            problems.append(f"{label}: {expression!r} is not on the AGPL-3.0 compatible allowlist")
    return problems


def test_runtime_dependencies_have_compatible_licenses() -> None:
    problems = _problems()
    assert not problems, "dependency license check failed:\n" + "\n".join(problems)


def test_runtime_closure_excludes_development_tools() -> None:
    closure = runtime_closure()
    assert {"fastapi", "sqlalchemy", "uvicorn", "starlette"} <= closure.keys()
    assert not {"pytest", "mypy", "ruff"} & closure.keys()


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("MIT", True),
        ("MIT OR GPL-2.0-only", True),
        ("MIT AND GPL-2.0-only", False),
        ("(MIT OR Apache-2.0) AND BSD-3-Clause", True),
        ("MIT and PSF-2.0", True),
        ("Apache-2.0 WITH LLVM-exception", True),
        ("GPL-2.0-only", False),
        ("SSPL-1.0", False),
        ("LicenseRef-Proprietary", False),
    ],
)
def test_expression_evaluation(expression: str, expected: bool) -> None:
    assert is_allowed(expression) is expected


@pytest.mark.parametrize("expression", ["", "MIT OR", "(MIT", "MIT Apache-2.0", "AND MIT", "M!T"])
def test_malformed_expressions_are_rejected(expression: str) -> None:
    with pytest.raises(ValueError, match=r"license expression|unexpected|missing|empty"):
        is_allowed(expression)


@pytest.mark.parametrize(
    ("expression", "legacy", "classifiers", "expected"),
    [
        ("MIT AND PSF-2.0", "ignored", [], "MIT AND PSF-2.0"),
        (None, "MIT License", [], "MIT"),
        (None, "BSD-3-Clause", [], "BSD-3-Clause"),
        (None, "Copyright (c) someone\nPermission is hereby granted...", [], None),
        (None, None, ["License :: OSI Approved :: MIT License"], "MIT"),
        (None, None, ["License :: OSI Approved :: BSD License"], None),
        (
            None,
            "",
            [
                "License :: OSI Approved :: MIT License",
                "License :: OSI Approved :: Python Software Foundation License",
            ],
            "MIT OR PSF-2.0",
        ),
        (None, "Proprietary", [], None),
    ],
)
def test_license_from_metadata(
    expression: str | None, legacy: str | None, classifiers: list[str], expected: str | None
) -> None:
    assert license_from_metadata(expression, legacy, classifiers) == expected
