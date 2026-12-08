"""Consistency checks for ``docs/security/THREAT_MODEL.md`` (WP-SEC1).

The acceptance criterion of the threat model is that every High and Critical
risk has an owner work package. These tests keep that true as the document
changes: they parse the risk tables, recompute each rating from likelihood
and impact, and check every owner against the work packages in
``docs/TASKS.md`` and the ones proposed in the threat model itself.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
THREAT_MODEL = REPO_ROOT / "docs" / "security" / "THREAT_MODEL.md"
TASKS = REPO_ROOT / "docs" / "TASKS.md"

RISK_ID = re.compile(r"^[A-Z]+-\d{2}$")
WP_ID = re.compile(r"\b([A-Z]{1,3})(\d{1,2})\b")
# "B9-B14" style ranges in TASKS.md, written with an en dash or a hyphen.
WP_RANGE = re.compile(r"\b([A-Z]{1,3})(\d{1,2})\s*[\u2013-]\s*\1?(\d{1,2})\b")
CELL_SEPARATOR = re.compile(r"(?<!\\)\|")

LEVELS = ("L", "M", "H")
RATINGS = ("Low", "Medium", "High", "Critical")
# Likelihood x impact matrix from section 1 of the threat model.
MATRIX = {
    ("L", "L"): "Low",
    ("L", "M"): "Low",
    ("L", "H"): "Medium",
    ("M", "L"): "Low",
    ("M", "M"): "Medium",
    ("M", "H"): "High",
    ("H", "L"): "Medium",
    ("H", "M"): "High",
    ("H", "H"): "Critical",
}
STRIDE = frozenset("STRIDE")
STATUSES = frozenset({"planned", "partial", "implemented", "accepted", "open"})
SEVERE = frozenset({"High", "Critical"})

RISK_COLUMNS = ["ID", "STRIDE", "Threat", "L/I", "Risk", "Mitigation", "Owner", "Status"]
REGISTER_COLUMNS = ["ID", "Risk", "Summary", "Owner"]
PROPOSED_COLUMNS = ["WP", "Work package", "Covers", "Proposed owner", "Depends on"]


@dataclass(frozen=True)
class Risk:
    id: str
    stride: str
    likelihood: str
    impact: str
    rating: str
    owners: tuple[str, ...]
    status: str


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in CELL_SEPARATOR.split(line.strip().strip("|"))]


def _sections(text: str) -> dict[str, str]:
    """Level-2 sections keyed by heading text."""
    sections: dict[str, str] = {}
    heading = ""
    lines: list[str] = []
    for line in text.splitlines():
        if line.startswith("## "):
            sections[heading] = "\n".join(lines)
            heading, lines = line[3:].strip(), []
        else:
            lines.append(line)
    sections[heading] = "\n".join(lines)
    return sections


def _section(keyword: str) -> str:
    matches = [body for title, body in _sections(_threat_model()).items() if keyword in title]
    assert len(matches) == 1, f"expected one section containing {keyword!r}"
    return matches[0]


def _table_rows(body: str, columns: list[str]) -> list[list[str]]:
    """Data rows of every table in ``body`` whose header is ``columns``."""
    rows: list[list[str]] = []
    in_table = False
    for line in body.splitlines():
        if not line.lstrip().startswith("|"):
            in_table = False
            continue
        cells = _cells(line)
        if cells == columns:
            in_table = True
        elif in_table and not set("".join(cells)) <= set("-: "):
            assert len(cells) == len(columns), f"malformed row: {line}"
            rows.append(cells)
    return rows


def _wp_ids(text: str) -> set[str]:
    return {prefix + number for prefix, number in WP_ID.findall(text)}


@cache
def _threat_model() -> str:
    return THREAT_MODEL.read_text(encoding="utf-8")


@cache
def _risks() -> tuple[Risk, ...]:
    risks: list[Risk] = []
    for cells in _table_rows(_section("STRIDE analysis"), RISK_COLUMNS):
        identifier, stride, _, li, rating, _, owner, status = cells
        likelihood, _, impact = li.partition("/")
        risks.append(
            Risk(
                id=identifier,
                stride=stride,
                likelihood=likelihood,
                impact=impact,
                rating=rating,
                owners=tuple(sorted(_wp_ids(owner))),
                status=status,
            )
        )
    return tuple(risks)


@cache
def _known_work_packages() -> frozenset[str]:
    tasks = TASKS.read_text(encoding="utf-8")
    known = _wp_ids(tasks)
    for prefix, start, end in WP_RANGE.findall(tasks):
        known.update(f"{prefix}{number}" for number in range(int(start), int(end) + 1))
    proposed = _table_rows(_section("Proposed work packages"), PROPOSED_COLUMNS)
    known.update(cells[0] for cells in proposed)
    return frozenset(known)


def test_risk_tables_are_found() -> None:
    # Guards against a formatting change that would make every other check vacuous.
    assert len(_risks()) >= 50


def test_risk_ids_are_well_formed_and_unique() -> None:
    ids = [risk.id for risk in _risks()]
    malformed = [identifier for identifier in ids if not RISK_ID.match(identifier)]
    duplicates = sorted({identifier for identifier in ids if ids.count(identifier) > 1})
    assert not malformed, f"malformed risk ids: {malformed}"
    assert not duplicates, f"duplicate risk ids: {duplicates}"


def test_stride_categories_are_valid() -> None:
    invalid = [
        risk.id
        for risk in _risks()
        if not risk.stride or not set(risk.stride.replace("/", "")) <= STRIDE
    ]
    assert not invalid, f"invalid STRIDE categories: {invalid}"


def test_ratings_follow_the_matrix() -> None:
    wrong = [
        f"{risk.id}: {risk.likelihood}/{risk.impact} is "
        f"{MATRIX.get((risk.likelihood, risk.impact))}, not {risk.rating}"
        for risk in _risks()
        if risk.likelihood not in LEVELS
        or risk.impact not in LEVELS
        or risk.rating not in RATINGS
        or MATRIX[(risk.likelihood, risk.impact)] != risk.rating
    ]
    assert not wrong, "ratings that do not match the matrix:\n" + "\n".join(wrong)


def test_statuses_are_valid() -> None:
    invalid = [f"{risk.id}: {risk.status}" for risk in _risks() if risk.status not in STATUSES]
    assert not invalid, f"invalid statuses: {invalid}"


def test_every_high_and_critical_risk_has_an_owner_work_package() -> None:
    unowned = [risk.id for risk in _risks() if risk.rating in SEVERE and not risk.owners]
    assert not unowned, f"High or Critical risks without an owner work package: {unowned}"


def test_owner_work_packages_exist() -> None:
    known = _known_work_packages()
    unknown = [
        f"{risk.id}: {owner}" for risk in _risks() for owner in risk.owners if owner not in known
    ]
    assert not unknown, f"owners that are not work packages in TASKS.md or section 9: {unknown}"


def test_register_lists_exactly_the_high_and_critical_risks() -> None:
    register = {
        cells[0]: (cells[1], tuple(sorted(_wp_ids(cells[3]))))
        for cells in _table_rows(_section("risk register"), REGISTER_COLUMNS)
    }
    severe = {risk.id: (risk.rating, risk.owners) for risk in _risks() if risk.rating in SEVERE}
    assert register == severe


def test_task_list_parsing_sees_ranges_and_security_packages() -> None:
    known = _known_work_packages()
    assert {"B2", "B12", "M7", "SEC1", "SEC5", "SEC6"} <= known
