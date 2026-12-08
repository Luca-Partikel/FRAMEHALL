"""FRAMEHALL metadata: what library files are and what is known about them.

Public interface for other modules (``docs/ARCHITECTURE.md`` section 4).
Import from here, not from the submodules. Design and naming rules:
``docs/metadata/``. This package reads names and file contents it is given;
it never walks or opens library files itself.
"""

from framehall.metadata.ids import (
    EXTERNAL_ID_KEYS,
    ExternalIdKey,
    clean_external_ids,
    normalize_external_id,
)
from framehall.metadata.matching import (
    MatchQuery,
    MatchResult,
    MatchState,
    ScoredCandidate,
    choose,
    normalize_title,
    score_candidate,
    title_similarity,
)
from framehall.metadata.models import (
    Attribution,
    Candidate,
    Details,
    EpisodeInfo,
    Image,
    ImageKind,
    MediaType,
    Person,
    Rating,
    SeasonInfo,
)
from framehall.metadata.naming import (
    AUDIO_EXTENSIONS,
    VIDEO_EXTENSIONS,
    LibraryKind,
    ParsedKind,
    ParsedMedia,
    parse_media_path,
)
from framehall.metadata.nfo import MAX_NFO_BYTES, NfoData, NfoKind, NfoPerson, read_nfo
from framehall.metadata.ratings import age_from_certification
from framehall.metadata.sidecars import (
    SUBTITLE_FORMATS,
    SidecarSubtitle,
    parse_sidecar_subtitle,
)

__all__ = [
    "AUDIO_EXTENSIONS",
    "EXTERNAL_ID_KEYS",
    "MAX_NFO_BYTES",
    "SUBTITLE_FORMATS",
    "VIDEO_EXTENSIONS",
    "Attribution",
    "Candidate",
    "Details",
    "EpisodeInfo",
    "ExternalIdKey",
    "Image",
    "ImageKind",
    "LibraryKind",
    "MatchQuery",
    "MatchResult",
    "MatchState",
    "MediaType",
    "NfoData",
    "NfoKind",
    "NfoPerson",
    "ParsedKind",
    "ParsedMedia",
    "Person",
    "Rating",
    "ScoredCandidate",
    "SeasonInfo",
    "SidecarSubtitle",
    "age_from_certification",
    "choose",
    "clean_external_ids",
    "normalize_external_id",
    "normalize_title",
    "parse_media_path",
    "parse_sidecar_subtitle",
    "read_nfo",
    "score_candidate",
    "title_similarity",
]
