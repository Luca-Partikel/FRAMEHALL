"""Provider capabilities and the per-item download decision.

A provider declares what it can do. "Download" is a capability, but having
it never means every item may be downloaded: :func:`decide_download` makes
the decision per item from the provider's download rules, the item's
licence, DRM state and availability, and the rights basis the administrator
recorded for the source. The result carries a reason that clients show.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from framehall.sources.models import Availability, LicenseInfo, RemoteItem


class Capability(StrEnum):
    """What a provider can do. The values are part of the API contract."""

    RESOLVE_ITEM = "resolve_item"
    LIST_PLAYLIST = "list_playlist"
    LIST_CHANNEL = "list_channel"
    LIST_DIRECTORY = "list_directory"
    SEARCH = "search"
    MONITOR = "monitor"
    LIST_FORMATS = "list_formats"
    SUBTITLES = "subtitles"
    DOWNLOAD = "download"
    EXTERNAL_LINK = "external_link"


class RightsBasis(StrEnum):
    """Why the administrator may store copies from a source.

    Recorded by an administrator, with the time and the user who recorded
    it: per download (``source_downloads``), per source with WP-S6.
    """

    RIGHTS_HOLDER = "rights_holder"
    WRITTEN_PERMISSION = "written_permission"


@dataclass(frozen=True, slots=True)
class DownloadRules:
    """When a provider's items may be downloaded at all.

    - ``own_storage``: the files are the administrator's own (local
      directories); every available item may be imported.
    - ``open_licenses``: SPDX ids of licences under which the operator
      allows downloads, for example ``CC-BY-4.0``.
    - ``rights_bases``: recorded rights bases that allow a download.
    - ``private_copy``: items the provider marks ``private_copy_eligible``
      may be downloaded as a private copy once the administrator has
      confirmed, in the provider's settings, that the copies are for private
      use only. Without that confirmation they are refused.

    Empty rules mean the provider never downloads (metadata and links only).
    """

    own_storage: bool = False
    open_licenses: frozenset[str] = frozenset()
    rights_bases: frozenset[RightsBasis] = frozenset()
    private_copy: bool = False

    @property
    def permits_any(self) -> bool:
        return (
            self.own_storage
            or bool(self.open_licenses)
            or bool(self.rights_bases)
            or self.private_copy
        )


class DownloadReason(StrEnum):
    """Why a download is or is not permitted. Part of the API contract."""

    OWN_STORAGE = "own_storage"
    OPEN_LICENSE = "open_license"
    RIGHTS_BASIS = "rights_basis"
    PRIVATE_COPY = "private_copy"
    NO_DOWNLOAD_CAPABILITY = "provider_offers_no_download"
    DRM_PROTECTED = "drm_protected"
    UNAVAILABLE = "unavailable"
    GEO_BLOCKED = "geo_blocked"
    NOT_YET_AVAILABLE = "not_yet_available"
    EXPIRED = "expired"
    RIGHTS_BASIS_REQUIRED = "rights_basis_required"
    PRIVATE_COPY_NOT_CONFIRMED = "private_copy_not_confirmed"
    NOT_PERMITTED_BY_OPERATOR = "not_permitted_by_operator"


@dataclass(frozen=True, slots=True)
class DownloadDecision:
    permitted: bool
    reason: DownloadReason
    license: LicenseInfo | None = None
    """The licence a permitted download relies on; store it with the file."""


def decide_download(
    *,
    capabilities: frozenset[Capability],
    rules: DownloadRules,
    item: RemoteItem,
    rights_basis: RightsBasis | None,
    now: datetime,
    private_copy_confirmed: bool = False,
) -> DownloadDecision:
    """Decide whether ``item`` may be downloaded.

    The checks run in a fixed order; the first failing check gives the
    reason. Protection measures (DRM, geo-blocking) and availability windows
    are checked before any permission, so no rights basis or confirmation
    can override them. ``private_copy_confirmed`` is the administrator's
    confirmation of private use in the provider's settings.
    """
    if now.utcoffset() is None:
        msg = "now must be timezone-aware"
        raise ValueError(msg)

    def deny(reason: DownloadReason) -> DownloadDecision:
        return DownloadDecision(permitted=False, reason=reason)

    if Capability.DOWNLOAD not in capabilities or not rules.permits_any:
        return deny(DownloadReason.NO_DOWNLOAD_CAPABILITY)
    if item.drm_protected:
        return deny(DownloadReason.DRM_PROTECTED)
    if item.availability is Availability.GEO_BLOCKED:
        return deny(DownloadReason.GEO_BLOCKED)
    if item.availability is Availability.UNAVAILABLE:
        return deny(DownloadReason.UNAVAILABLE)
    if item.available_from is not None and now < item.available_from:
        return deny(DownloadReason.NOT_YET_AVAILABLE)
    if item.available_until is not None and now >= item.available_until:
        return deny(DownloadReason.EXPIRED)

    if rules.own_storage:
        return DownloadDecision(permitted=True, reason=DownloadReason.OWN_STORAGE)
    if (
        item.license is not None
        and item.license.spdx_id is not None
        and item.license.spdx_id in rules.open_licenses
    ):
        return DownloadDecision(
            permitted=True, reason=DownloadReason.OPEN_LICENSE, license=item.license
        )
    if rights_basis is not None and rights_basis in rules.rights_bases:
        return DownloadDecision(permitted=True, reason=DownloadReason.RIGHTS_BASIS)
    if rules.private_copy and item.private_copy_eligible:
        if private_copy_confirmed:
            return DownloadDecision(permitted=True, reason=DownloadReason.PRIVATE_COPY)
        return deny(DownloadReason.PRIVATE_COPY_NOT_CONFIRMED)
    if rules.rights_bases:
        return deny(DownloadReason.RIGHTS_BASIS_REQUIRED)
    return deny(DownloadReason.NOT_PERMITTED_BY_OPERATOR)
