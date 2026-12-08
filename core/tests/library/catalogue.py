"""A small library written straight into the database, for browsing tests."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.db.session import create_sessionmaker
from framehall.library.models import (
    AnalysisState,
    ItemKind,
    Library,
    LibraryKind,
    LibraryRoot,
    MediaItem,
    MediaVersion,
)
from framehall.library.scan import sort_title

ANALYSIS: dict[str, Any] = {
    "analysis_version": 1,
    "media_kind": "video",
    "container": "matroska",
    "format_names": ["matroska", "webm"],
    "size_bytes": 1000,
    "duration_seconds": 6000.0,
    "video_streams": [
        {
            "index": 0,
            "codec": "hevc",
            "kind": "video",
            "width": 3840,
            "height": 1608,
            "hdr_format": "hdr10",
            "bit_depth": 10,
            "frame_rate": {"numerator": 24000, "denominator": 1001},
        }
    ],
    "audio_streams": [
        {
            "index": 1,
            "codec": "truehd",
            "kind": "audio",
            "channels": 8,
            "language": "eng",
            "title": "Atmos",
            "disposition": {"default": True},
        }
    ],
    "subtitle_streams": [
        {
            "index": 2,
            "codec": "subrip",
            "kind": "subtitle",
            "language": "deu",
            "text_based": True,
            "disposition": {"forced": True},
        },
        {"index": 3, "codec": "hdmv_pgs_subtitle", "kind": "subtitle", "text_based": False},
    ],
}


@dataclass
class Catalogue:
    library_id: uuid.UUID
    root: str
    ids: dict[str, uuid.UUID] = field(default_factory=dict)


async def build(db_engine: AsyncEngine, media_dir: Path) -> Catalogue:
    """Movies rated 0, 12, 16 and unrated; a show rated 12 with two seasons."""
    sessions = create_sessionmaker(db_engine)
    base = datetime(2026, 1, 1, tzinfo=UTC)
    async with sessions() as db:
        library = Library(name="Alles", kind=LibraryKind.MOVIES)
        db.add(library)
        await db.flush()
        root = LibraryRoot(library_id=library.id, path=str(media_dir))
        db.add(root)
        await db.flush()
        catalogue = Catalogue(library_id=library.id, root=str(media_dir))

        async def item(name: str, kind: ItemKind, title: str, **values: Any) -> MediaItem:
            created = base + timedelta(days=len(catalogue.ids))
            row = MediaItem(
                library_id=library.id,
                kind=kind,
                match_key=f"{kind}:{name}",
                title=title,
                sort_title=sort_title(title),
                created_at=created,
                **values,
            )
            db.add(row)
            await db.flush()
            catalogue.ids[name] = row.id
            if kind in (ItemKind.MOVIE, ItemKind.EPISODE):
                db.add(
                    MediaVersion(
                        item_id=row.id,
                        library_id=library.id,
                        root_id=root.id,
                        relative_path=f"{name}.mkv",
                        file_name=f"{name}.mkv",
                        size_bytes=1000,
                        mtime_ns=1,
                        container="matroska",
                        duration_seconds=values.get("duration_seconds"),
                        height=1608,
                        analysis=ANALYSIS,
                        analysis_state=AnalysisState.ANALYZED,
                        external_subtitles=[
                            {
                                "path": f"{name}.en.sdh.srt",
                                "language": "eng",
                                "forced": False,
                                "sdh": True,
                                "default": False,
                                "format": "subrip",
                                "label": None,
                            }
                        ],
                    )
                )
            return row

        await item(
            "bambi",
            ItemKind.MOVIE,
            "Bambi",
            year=1942,
            age_rating=0,
            genres=["Animation"],
            duration_seconds=4200.0,
        )
        await item(
            "matrix",
            ItemKind.MOVIE,
            "The Matrix",
            year=1999,
            age_rating=16,
            genres=["Action", "Sci-Fi"],
            duration_seconds=8160.0,
        )
        await item(
            "hook",
            ItemKind.MOVIE,
            "Hook",
            year=1991,
            age_rating=12,
            genres=["Adventure"],
            duration_seconds=8520.0,
        )
        await item("home", ItemKind.MOVIE, "100% Home_Video", year=2020, duration_seconds=600.0)
        show = await item("dark", ItemKind.SHOW, "Dark", year=2017, age_rating=12)
        s1 = await item(
            "s1",
            ItemKind.SEASON,
            "Season 1",
            parent_id=show.id,
            show_id=show.id,
            season_number=1,
            age_rating=12,
        )
        s2 = await item(
            "s2",
            ItemKind.SEASON,
            "Season 2",
            parent_id=show.id,
            show_id=show.id,
            season_number=2,
            age_rating=12,
        )
        for season, number in ((s1, 1), (s1, 2), (s2, 1)):
            await item(
                f"e{season.season_number}{number}",
                ItemKind.EPISODE,
                f"Episode {season.season_number}x{number}",
                parent_id=season.id,
                show_id=show.id,
                season_number=season.season_number,
                episode_number=number,
                age_rating=12,
                duration_seconds=3000.0,
            )
        # An artist for all ages with one album for all and one rated 16.
        artist = await item("band", ItemKind.ARTIST, "Die Band", age_rating=0)
        await item("album0", ItemKind.ALBUM, "Kinderlieder", parent_id=artist.id, age_rating=0)
        await item("album16", ItemKind.ALBUM, "Live", parent_id=artist.id, age_rating=16)
        await db.commit()
    return catalogue
