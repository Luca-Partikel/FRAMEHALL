"""Library roots are pinned by identity for opening files at use time (LR-2)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.config import Settings
from framehall.db.session import create_sessionmaker
from framehall.library.models import Library, LibraryKind, LibraryRoot
from framehall.library.pins import forget_pins, pinned_roots
from framehall.media import MediaError, open_media_file


async def test_pinned_roots(
    db_engine: AsyncEngine, settings: Settings, media_dir: Path, tmp_path: Path
) -> None:
    forget_pins()
    sessions = create_sessionmaker(db_engine)
    films = media_dir / "Filme"
    (films / "Hook").mkdir(parents=True)
    (films / "Hook" / "Hook.mp4").write_bytes(b"x" * 10)
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    async with sessions() as db:
        library = Library(name="Filme", kind=LibraryKind.MOVIES)
        db.add(library)
        await db.flush()
        db.add(LibraryRoot(library_id=library.id, path=str(films)))
        # A root that is (no longer) inside the media folders is left out.
        db.add(LibraryRoot(library_id=library.id, path=str(outside)))
        await db.commit()
        roots = await pinned_roots(db, settings)
    assert [root.path for root in roots] == [films]
    with open_media_file(films / "Hook" / "Hook.mp4", roots) as opened:
        assert opened.size == 10

    # The root folder replaced by another one: the pinned identity refuses it.
    shutil.move(films, media_dir / "Filme-alt")
    (films / "Hook").mkdir(parents=True)
    (films / "Hook" / "Hook.mp4").write_bytes(b"y" * 10)
    async with sessions() as db:
        same = await pinned_roots(db, settings)
    assert same == roots
    with pytest.raises(MediaError):
        open_media_file(films / "Hook" / "Hook.mp4", same)

    # A root no library uses any more is forgotten and pinned afresh when it returns.
    async with sessions() as db:
        await db.execute(delete(LibraryRoot))
        await db.commit()
        assert await pinned_roots(db, settings) == []
        db.add(LibraryRoot(library_id=library.id, path=str(films)))
        await db.commit()
        [fresh] = await pinned_roots(db, settings)
    assert fresh != roots[0]
    with open_media_file(films / "Hook" / "Hook.mp4", [fresh]) as opened:
        assert opened.size == 10
    forget_pins()
