"""Per-item download decisions."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from framehall.sources import (
    Availability,
    Capability,
    DownloadReason,
    DownloadRules,
    ItemKind,
    LicenseInfo,
    RemoteItem,
    RightsBasis,
    decide_download,
)

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
CC_BY = LicenseInfo(name="CC BY 4.0", spdx_id="CC-BY-4.0", attribution="ZDF/Terra X")
ITEM = RemoteItem(
    provider_id="p", external_id="1", kind=ItemKind.VIDEO, title="t", url="https://a.example/1"
)
WITH_DOWNLOAD = frozenset({Capability.RESOLVE_ITEM, Capability.DOWNLOAD})
RIGHTS = DownloadRules(rights_bases=frozenset({RightsBasis.RIGHTS_HOLDER}))
OPEN = DownloadRules(open_licenses=frozenset({"CC-BY-4.0", "CC-BY-SA-4.0"}))
OWN = DownloadRules(own_storage=True)


def decide(
    item: RemoteItem = ITEM,
    *,
    rules: DownloadRules = RIGHTS,
    capabilities: frozenset[Capability] = WITH_DOWNLOAD,
    basis: RightsBasis | None = None,
) -> tuple[bool, DownloadReason]:
    decision = decide_download(
        capabilities=capabilities, rules=rules, item=item, rights_basis=basis, now=NOW
    )
    return decision.permitted, decision.reason


def test_no_download_capability() -> None:
    assert decide(
        capabilities=frozenset({Capability.RESOLVE_ITEM}), basis=RightsBasis.RIGHTS_HOLDER
    ) == (
        False,
        DownloadReason.NO_DOWNLOAD_CAPABILITY,
    )
    assert decide(rules=DownloadRules(), basis=RightsBasis.RIGHTS_HOLDER) == (
        False,
        DownloadReason.NO_DOWNLOAD_CAPABILITY,
    )


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"drm_protected": True}, DownloadReason.DRM_PROTECTED),
        ({"availability": Availability.GEO_BLOCKED}, DownloadReason.GEO_BLOCKED),
        ({"availability": Availability.UNAVAILABLE}, DownloadReason.UNAVAILABLE),
        ({"available_from": NOW + timedelta(hours=1)}, DownloadReason.NOT_YET_AVAILABLE),
        ({"available_until": NOW}, DownloadReason.EXPIRED),
        ({"available_until": NOW - timedelta(days=1)}, DownloadReason.EXPIRED),
    ],
)
@pytest.mark.parametrize("rules", [RIGHTS, OPEN, OWN])
def test_protection_and_availability_override_every_permission(
    change: dict[str, object], reason: DownloadReason, rules: DownloadRules
) -> None:
    item = replace(ITEM, license=CC_BY, **change)  # type: ignore[arg-type]
    assert decide(item, rules=rules, basis=RightsBasis.RIGHTS_HOLDER) == (False, reason)


def test_rights_basis_required_and_accepted() -> None:
    assert decide() == (False, DownloadReason.RIGHTS_BASIS_REQUIRED)
    assert decide(basis=RightsBasis.WRITTEN_PERMISSION) == (
        False,
        DownloadReason.RIGHTS_BASIS_REQUIRED,
    )
    assert decide(basis=RightsBasis.RIGHTS_HOLDER) == (True, DownloadReason.RIGHTS_BASIS)


def test_open_license_matches_spdx_id_only() -> None:
    decision = decide_download(
        capabilities=WITH_DOWNLOAD,
        rules=OPEN,
        item=replace(ITEM, license=CC_BY),
        rights_basis=None,
        now=NOW,
    )
    assert decision.permitted
    assert decision.reason is DownloadReason.OPEN_LICENSE
    assert decision.license == CC_BY

    by_name_only = LicenseInfo(name="CC-BY-4.0")
    other = LicenseInfo(name="CC BY-NC", spdx_id="CC-BY-NC-4.0")
    for license_info in (None, by_name_only, other):
        assert decide(replace(ITEM, license=license_info), rules=OPEN) == (
            False,
            DownloadReason.NOT_PERMITTED_BY_OPERATOR,
        )


def test_rights_basis_does_not_unlock_open_license_only_provider() -> None:
    assert decide(rules=OPEN, basis=RightsBasis.RIGHTS_HOLDER) == (
        False,
        DownloadReason.NOT_PERMITTED_BY_OPERATOR,
    )


def test_own_storage() -> None:
    assert decide(rules=OWN) == (True, DownloadReason.OWN_STORAGE)


def test_availability_window_open() -> None:
    item = replace(
        ITEM, available_from=NOW - timedelta(days=1), available_until=NOW + timedelta(seconds=1)
    )
    assert decide(item, basis=RightsBasis.RIGHTS_HOLDER) == (True, DownloadReason.RIGHTS_BASIS)


def test_naive_times_are_refused() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        replace(ITEM, available_until=datetime(2026, 12, 8))
    with pytest.raises(ValueError, match="timezone-aware"):
        decide_download(
            capabilities=WITH_DOWNLOAD,
            rules=RIGHTS,
            item=ITEM,
            rights_basis=None,
            now=datetime(2026, 12, 8),
        )


def test_item_validation() -> None:
    with pytest.raises(ValueError, match="external_id"):
        replace(ITEM, external_id="")
    with pytest.raises(ValueError, match="duration"):
        replace(ITEM, duration_seconds=-1)


# Private copies after the administrator's confirmation (MediathekView)

PRIVATE = DownloadRules(private_copy=True)
ELIGIBLE = replace(ITEM, private_copy_eligible=True)


def decide_private(
    item: RemoteItem = ELIGIBLE, *, confirmed: bool, rules: DownloadRules = PRIVATE
) -> tuple[bool, DownloadReason]:
    decision = decide_download(
        capabilities=frozenset({Capability.SEARCH, Capability.DOWNLOAD}),
        rules=rules,
        item=item,
        rights_basis=None,
        now=NOW,
        private_copy_confirmed=confirmed,
    )
    return decision.permitted, decision.reason


def test_private_copy_needs_confirmation_and_an_eligible_item() -> None:
    assert PRIVATE.permits_any
    assert decide_private(confirmed=False) == (False, DownloadReason.PRIVATE_COPY_NOT_CONFIRMED)
    assert decide_private(confirmed=True) == (True, DownloadReason.PRIVATE_COPY)
    assert decide_private(ITEM, confirmed=True) == (
        False,
        DownloadReason.NOT_PERMITTED_BY_OPERATOR,
    )
    both = DownloadRules(private_copy=True, rights_bases=frozenset({RightsBasis.RIGHTS_HOLDER}))
    assert decide_private(ITEM, confirmed=True, rules=both) == (
        False,
        DownloadReason.RIGHTS_BASIS_REQUIRED,
    )
    # A provider without private_copy rules ignores eligibility and confirmation.
    assert decide_private(confirmed=True, rules=RIGHTS) == (
        False,
        DownloadReason.RIGHTS_BASIS_REQUIRED,
    )


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"drm_protected": True}, DownloadReason.DRM_PROTECTED),
        ({"availability": Availability.GEO_BLOCKED}, DownloadReason.GEO_BLOCKED),
        ({"availability": Availability.UNAVAILABLE}, DownloadReason.UNAVAILABLE),
        ({"available_from": NOW + timedelta(days=1)}, DownloadReason.NOT_YET_AVAILABLE),
        ({"available_until": NOW}, DownloadReason.EXPIRED),
    ],
)
def test_confirmation_never_overrides_protection(
    change: dict[str, object], reason: DownloadReason
) -> None:
    item = replace(ELIGIBLE, **change)  # type: ignore[arg-type]
    assert decide_private(item, confirmed=True) == (False, reason)
