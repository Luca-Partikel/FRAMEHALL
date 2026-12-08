"""FRAMEHALL metadata: what library files are and what is known about them.

Public interface for other modules (``docs/ARCHITECTURE.md`` section 4).
Import from here, not from the submodules. Design and naming rules:
``docs/metadata/``. This package reads names and file contents it is given;
it never walks or opens library files itself.
"""

from framehall.metadata.genres import (
    GENRE_KEYS,
    TMDB_GENRES,
    genre_keys,
    genre_keys_of,
    genre_name,
)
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
    season_folder_number,
    title_fallbacks,
    title_without_labels,
)
from framehall.metadata.nfo import MAX_NFO_BYTES, NfoData, NfoKind, NfoPerson, read_nfo
from framehall.metadata.ratings import age_from_certification
from framehall.metadata.search import split_title_year, year_range
from framehall.metadata.sidecars import (
    SUBTITLE_FORMATS,
    SidecarSubtitle,
    parse_sidecar_subtitle,
)
from framehall.metadata.similar import (
    ProfilePerson,
    Reason,
    Role,
    Similarity,
    Suggestion,
    TitleProfile,
    name_key,
    profile_from_details,
    role_of_job,
    score_similarity,
    suggest,
)

__all__ = [
    "AUDIO_EXTENSIONS",
    "EXTERNAL_ID_KEYS",
    "GENRE_KEYS",
    "MAX_NFO_BYTES",
    "SUBTITLE_FORMATS",
    "TMDB_GENRES",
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
    "ProfilePerson",
    "Rating",
    "Reason",
    "Role",
    "ScoredCandidate",
    "SeasonInfo",
    "SidecarSubtitle",
    "Similarity",
    "Suggestion",
    "TitleProfile",
    "age_from_certification",
    "choose",
    "clean_external_ids",
    "genre_keys",
    "genre_keys_of",
    "genre_name",
    "name_key",
    "normalize_external_id",
    "normalize_title",
    "parse_media_path",
    "parse_sidecar_subtitle",
    "profile_from_details",
    "read_nfo",
    "role_of_job",
    "score_candidate",
    "score_similarity",
    "season_folder_number",
    "split_title_year",
    "suggest",
    "title_fallbacks",
    "title_similarity",
    "title_without_labels",
    "year_range",
]
