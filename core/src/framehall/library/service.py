"""Libraries and their roots (WP-B9).

Changing roots takes a transaction-scoped advisory lock, so two requests
cannot add overlapping roots at the same time. Removing a root removes the
items of its files from FRAMEHALL; the files themselves are never touched.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from sqlalchemy import delete, exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from framehall.api.errors import AppError
from framehall.auth.dependencies import Principal
from framehall.auth.service import RequestOrigin, require_recent_password
from framehall.config import Settings
from framehall.events.bus import Audience, Event, publish_after_commit
from framehall.events.types import LIBRARY_UPDATED
from framehall.jobs.models import Job, JobState
from framehall.jobs.service import cancel_job, enqueue
from framehall.library.jobs import SCAN, ScanPayload, scan_idempotency_key
from framehall.library.models import (
    PLAYABLE_KINDS,
    ItemKind,
    Library,
    LibraryRoot,
    MediaItem,
    MediaVersion,
    RootProblemKind,
    ScanState,
)
from framehall.library.roots import (
    is_within,
    media_roots,
    overlaps,
    protected_dirs,
    resolve_inside_roots,
    resolve_library_root,
)
from framehall.profiles.restrictions import ContentRestriction
from framehall.server.audit import record_audit_event

# pg_advisory_xact_lock key for changes to library roots ("FHLR").
ROOTS_LOCK = 0x46484C52
# Items listed at the top of a library.
TOP_LEVEL_KINDS = (ItemKind.MOVIE, ItemKind.SHOW, ItemKind.ARTIST, ItemKind.VIDEO)


class LibraryNotFoundError(AppError):
    def __init__(self) -> None:
        super().__init__(404, "library_not_found", "There is no library with this id.")


class LibraryNameTakenError(AppError):
    def __init__(self) -> None:
        super().__init__(409, "library_name_taken", "Another library already has this name.")


class LibraryRootInUseError(AppError):
    def __init__(self) -> None:
        super().__init__(
            409,
            "library_root_in_use",
            "A folder is, contains or lies inside a folder of a library (or of this request).",
        )


class NotALibraryRootError(AppError):
    def __init__(self) -> None:
        super().__init__(
            422, "not_a_library_root", "A folder of the request is not a root of this library."
        )


class ImportRootError(AppError):
    """A folder that may not take imports (Security IR-1); ``reason`` says why."""

    def __init__(self, reason: str) -> None:
        super().__init__(
            422,
            "import_root_invalid",
            "Imports go only into a folder that is itself the root of one library, "
            "inside the media folders, overlapping no other library.",
            extensions={"reason": reason},
        )
        self.reason = reason


def _audit(
    db: AsyncSession,
    action: str,
    principal: Principal,
    origin: RequestOrigin,
    library_id: uuid.UUID,
    details: dict[str, Any] | None = None,
) -> None:
    record_audit_event(
        db,
        action,
        actor_user_id=principal.user_id,
        target_type="library",
        target_id=library_id,
        ip_address=origin.ip_address,
        request_id=origin.request_id,
        details=details,
    )


async def _commit(db: AsyncSession) -> None:
    """Commit; a concurrent request that took the same name or root loses with a 409."""
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        text = str(exc.orig)
        if "uq_libraries_lower_name" in text:
            raise LibraryNameTakenError from exc
        if "uq_library_roots_path" in text:
            raise LibraryRootInUseError from exc
        raise


def announce(db: AsyncSession, library_id: uuid.UUID, change: str) -> None:
    publish_after_commit(
        db,
        Event(
            LIBRARY_UPDATED,
            {"library_id": library_id, "change": change},
            Audience(signed_in=True),
        ),
    )


async def get_library(
    db: AsyncSession, library_id: uuid.UUID, *, for_update: bool = False
) -> Library:
    library = await db.get(
        Library, library_id, with_for_update=for_update or None, populate_existing=for_update
    )
    if library is None:
        raise LibraryNotFoundError
    return library


async def list_libraries(db: AsyncSession) -> list[Library]:
    return list(await db.scalars(select(Library).order_by(func.lower(Library.name), Library.id)))


async def item_counts(
    db: AsyncSession, restriction: ContentRestriction, library_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """Top-level items per library that the restriction allows."""
    if not library_ids:
        return {}
    rows = await db.execute(
        select(MediaItem.library_id, func.count())
        .where(
            MediaItem.library_id.in_(library_ids),
            MediaItem.kind.in_(TOP_LEVEL_KINDS),
            restriction.where(MediaItem.age_rating),
        )
        .group_by(MediaItem.library_id)
    )
    return {library_id: count for library_id, count in rows}


async def root_problems(
    db: AsyncSession, library_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[tuple[str, RootProblemKind, int]]]:
    """Each library's roots with a problem: path, problem and the items with a
    file in the root, sorted by path."""
    problems: dict[uuid.UUID, list[tuple[str, RootProblemKind, int]]] = {
        library_id: [] for library_id in library_ids
    }
    if not library_ids:
        return problems
    items = (
        select(func.count(func.distinct(MediaVersion.item_id)))
        .where(MediaVersion.root_id == LibraryRoot.id)
        .scalar_subquery()
    )
    rows = await db.execute(
        select(LibraryRoot.library_id, LibraryRoot.path, LibraryRoot.problem, items)
        .where(LibraryRoot.library_id.in_(library_ids), LibraryRoot.problem.is_not(None))
        .order_by(LibraryRoot.path)
    )
    for library_id, path, problem, count in rows:
        problems[library_id].append((path, problem, count))
    return problems


async def root_paths(
    db: AsyncSession, library_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[str]]:
    paths: dict[uuid.UUID, list[str]] = {library_id: [] for library_id in library_ids}
    if not library_ids:
        return paths
    rows = await db.execute(
        select(LibraryRoot.library_id, LibraryRoot.path)
        .where(LibraryRoot.library_id.in_(library_ids))
        .order_by(LibraryRoot.path)
    )
    for library_id, path in rows:
        paths[library_id].append(path)
    return paths


async def scan_job_states(
    db: AsyncSession, libraries: Iterable[Library]
) -> dict[uuid.UUID, JobState]:
    job_ids = [library.scan_job_id for library in libraries if library.scan_job_id is not None]
    if not job_ids:
        return {}
    rows = await db.execute(select(Job.id, Job.state).where(Job.id.in_(job_ids)))
    return {job_id: state for job_id, state in rows}


def effective_scan_state(library: Library, job_states: dict[uuid.UUID, JobState]) -> ScanState:
    """The scan state, corrected when the scan job ended without saying so (a crash)."""
    if library.scan_state not in (ScanState.QUEUED, ScanState.RUNNING):
        return library.scan_state
    state = job_states.get(library.scan_job_id) if library.scan_job_id else None
    if state is None or state in (JobState.FAILED, JobState.CANCELLED):
        return ScanState.FAILED if state == JobState.FAILED else ScanState.IDLE
    if state == JobState.SUCCEEDED:
        return ScanState.IDLE
    return library.scan_state


async def _ensure_name_free(
    db: AsyncSession, name: str, *, library_id: uuid.UUID | None = None
) -> None:
    statement = select(exists().where(func.lower(Library.name) == name.lower()))
    if library_id is not None:
        statement = select(
            exists().where(func.lower(Library.name) == name.lower(), Library.id != library_id)
        )
    if await db.scalar(statement):
        raise LibraryNameTakenError


async def check_roots(
    db: AsyncSession,
    settings: Settings,
    raw_roots: Sequence[str],
    *,
    library_id: uuid.UUID | None = None,
) -> list[Path]:
    """Resolve and check roots; takes the roots lock until the transaction ends."""
    resolved: list[Path] = []
    for raw in raw_roots:
        # Resolving touches the file system (possibly a network share): not on the event loop.
        real = await asyncio.to_thread(resolve_library_root, raw, settings)
        if real not in resolved:
            resolved.append(real)
    for index, first in enumerate(resolved):
        if any(overlaps(first, second) for second in resolved[index + 1 :]):
            raise LibraryRootInUseError
    await db.execute(select(func.pg_advisory_xact_lock(ROOTS_LOCK)))
    rows = await db.execute(select(LibraryRoot.library_id, LibraryRoot.path))
    for owner, path in rows:
        if owner == library_id:
            continue
        if any(overlaps(Path(path), root) for root in resolved):
            raise LibraryRootInUseError
    return resolved


async def schedule_scan(
    db: AsyncSession, library: Library, *, full: bool, created_by: uuid.UUID | None
) -> Job:
    """Queue a scan, or return the scan already waiting or running for the library.

    A running scan may have walked past a folder that changed since, so it is
    asked to walk the library once more when it is done (``scan_again``).
    """
    job = await enqueue(
        db,
        SCAN,
        ScanPayload(library_id=library.id, full=full),
        idempotency_key=scan_idempotency_key(library.id),
        created_by=created_by,
    )
    if job.state == JobState.RUNNING:
        library.scan_again = True
    else:
        library.scan_state = ScanState.QUEUED
    library.scan_job_id = job.id
    return job


async def library_for_path(db: AsyncSession, settings: Settings, path: Path) -> Library | None:
    """The library whose root holds ``path`` (resolved; inside the media folders), if any.

    A lookup only: imports pick their library with ``import_library``, which
    also refuses links and overlapping roots (Security IR-1).
    """
    real = await asyncio.to_thread(resolve_inside_roots, path, media_roots(settings))
    if real is None:
        return None
    best: tuple[int, uuid.UUID] | None = None
    for library_id, root in await db.execute(select(LibraryRoot.library_id, LibraryRoot.path)):
        if is_within(real, Path(root)) and (best is None or len(root) > best[0]):
            best = (len(root), library_id)
    return await db.get(Library, best[1]) if best is not None else None


async def import_library(db: AsyncSession, settings: Settings, path: Path) -> Library:
    """The library that imports into ``path`` belong to, locked for the scan request.

    Enforces Security IR-1, so call it at every import attempt: ``path`` is
    the real path of an existing folder (no link anywhere in it), lies inside
    the media folders without being one of them, is exactly the root of a
    library, and no other library root contains it or lies inside it. Raises
    ``ImportRootError`` (reason ``outside_media_roots``, ``link``,
    ``media_root``, ``not_a_library_root`` or ``overlapping_root``).
    """
    roots = media_roots(settings)
    real = await asyncio.to_thread(resolve_inside_roots, path, roots)
    if real is None or not path.is_absolute():
        raise ImportRootError("outside_media_roots")
    if real != path:
        raise ImportRootError("link")
    if real in roots:
        raise ImportRootError("media_root")
    if any(overlaps(real, item) for item in protected_dirs(settings)):
        raise ImportRootError("outside_media_roots")
    library_roots = list(await db.execute(select(LibraryRoot.library_id, LibraryRoot.path)))
    owner = next((library_id for library_id, root in library_roots if Path(root) == real), None)
    if owner is None:
        raise ImportRootError("not_a_library_root")
    if any(Path(root) != real and overlaps(real, Path(root)) for _, root in library_roots):
        raise ImportRootError("overlapping_root")
    return await get_library(db, owner, for_update=True)


async def request_scan(db: AsyncSession, library: Library) -> Job:
    """Ask for a normal scan of ``library`` after files were added to it.

    Returns the scan waiting or running; a running one walks the library once
    more when it is done. The caller commits, then calls ``wake_workers``.
    """
    job = await schedule_scan(db, library, full=False, created_by=None)
    announce(db, library.id, "scan_queued")
    return job


async def create_library(
    db: AsyncSession,
    settings: Settings,
    principal: Principal,
    origin: RequestOrigin,
    *,
    name: str,
    kind: Any,
    language: str | None,
    roots: Sequence[str],
) -> Library:
    await _ensure_name_free(db, name)
    resolved = await check_roots(db, settings, roots)
    library = Library(name=name, kind=kind, language=language)
    db.add(library)
    await db.flush()
    db.add_all(LibraryRoot(library_id=library.id, path=str(root)) for root in resolved)
    await db.flush()
    await schedule_scan(db, library, full=False, created_by=principal.user_id)
    _audit(
        db,
        "library.created",
        principal,
        origin,
        library.id,
        {"name": name, "kind": str(kind), "roots": [str(root) for root in resolved]},
    )
    announce(db, library.id, "created")
    await _commit(db)
    return library


async def update_library(
    db: AsyncSession,
    settings: Settings,
    principal: Principal,
    origin: RequestOrigin,
    library_id: uuid.UUID,
    changes: dict[str, Any],
) -> Library:
    library = await get_library(db, library_id, for_update=True)
    audit: dict[str, Any] = {}
    if "name" in changes and changes["name"] != library.name:
        await _ensure_name_free(db, changes["name"], library_id=library.id)
        audit["name"] = {"from": library.name, "to": changes["name"]}
        library.name = changes["name"]
    if "language" in changes and changes["language"] != library.language:
        audit["language"] = {"from": library.language, "to": changes["language"]}
        library.language = changes["language"]
    if changes.get("roots") is not None:
        checked = await check_roots(db, settings, changes["roots"], library_id=library.id)
        resolved = {str(root) for root in checked}
        current = {
            root.path: root
            for root in await db.scalars(
                select(LibraryRoot).where(LibraryRoot.library_id == library.id)
            )
        }
        removed = [root.id for path, root in current.items() if path not in resolved]
        added = sorted(resolved - current.keys())
        if removed or added:
            audit["roots"] = {
                "added": added,
                "removed": sorted(path for path in current if path not in resolved),
            }
        if removed:
            # Removing a root deletes its items with their progress, like a
            # library delete: the same recent-password check (Security LIB-4).
            require_recent_password(principal.session)
            await db.execute(delete(LibraryRoot).where(LibraryRoot.id.in_(removed)))
            await remove_orphan_items(db, library.id)
        db.add_all(LibraryRoot(library_id=library.id, path=path) for path in added)
        if added:
            await db.flush()
            await schedule_scan(db, library, full=False, created_by=principal.user_id)
    if audit:
        _audit(db, "library.updated", principal, origin, library.id, audit)
        library.updated_at = func.now()
        announce(db, library.id, "updated")
    await _commit(db)
    await db.refresh(library)
    return library


async def delete_library(
    db: AsyncSession, principal: Principal, origin: RequestOrigin, library_id: uuid.UUID
) -> None:
    """Remove a library and everything FRAMEHALL knows about its files; files stay."""
    require_recent_password(principal.session)
    library = await get_library(db, library_id, for_update=True)
    if library.scan_job_id is not None:
        job = await db.get(Job, library.scan_job_id)
        if job is not None and not job.state.is_final:
            await cancel_job(db, job.id)
    _audit(db, "library.deleted", principal, origin, library.id, {"name": library.name})
    await db.delete(library)
    announce(db, library_id, "deleted")
    await _commit(db)


async def start_scan(
    db: AsyncSession, principal: Principal, library_id: uuid.UUID, *, full: bool
) -> Job:
    library = await get_library(db, library_id, for_update=True)
    job = await schedule_scan(db, library, full=full, created_by=principal.user_id)
    announce(db, library.id, "scan_queued")
    await _commit(db)
    return job


async def remove_empty_roots(
    db: AsyncSession,
    principal: Principal,
    origin: RequestOrigin,
    library_id: uuid.UUID,
    roots: Sequence[str],
) -> Job:
    """Mark roots whose entries go if the scan finds them empty, and queue that
    scan (or take the one queued or running). Needs a recently confirmed
    password, like deleting the library.

    The scan, not this request, checks the folders: a root with files again or
    one it cannot reach keeps every entry. A mark names the scan job, so only
    that job acts on it; one it leaves (a failed scan) is cleared unused.
    """
    require_recent_password(principal.session)
    library = await get_library(db, library_id, for_update=True)
    wanted = sorted(set(roots))
    marked = list(
        await db.scalars(
            select(LibraryRoot)
            .where(LibraryRoot.library_id == library.id, LibraryRoot.path.in_(wanted))
            .with_for_update()
        )
    )
    if len(marked) != len(wanted):
        raise NotALibraryRootError
    job = await schedule_scan(db, library, full=False, created_by=principal.user_id)
    for root in marked:
        root.remove_if_empty_job_id = job.id
    _audit(db, "library.empty_roots_removal", principal, origin, library.id, {"roots": wanted})
    announce(db, library.id, "scan_queued")
    await _commit(db)
    return job


async def remove_orphan_items(db: AsyncSession, library_id: uuid.UUID) -> list[MediaItem]:
    """Delete items left without files: playable items without versions, then
    seasons without episodes, shows without seasons, albums without tracks and
    artists without albums. Returns the deleted items (for events)."""
    removed: list[MediaItem] = []
    version = aliased(MediaVersion)
    orphans = list(
        await db.scalars(
            select(MediaItem).where(
                MediaItem.library_id == library_id,
                MediaItem.kind.in_(PLAYABLE_KINDS),
                ~exists().where(version.item_id == MediaItem.id),
            )
        )
    )
    removed.extend(orphans)
    child = aliased(MediaItem)
    for kind in (ItemKind.SEASON, ItemKind.SHOW, ItemKind.ALBUM, ItemKind.ARTIST):
        if orphans:
            await db.execute(
                delete(MediaItem).where(MediaItem.id.in_([item.id for item in orphans]))
            )
        orphans = list(
            await db.scalars(
                select(MediaItem).where(
                    MediaItem.library_id == library_id,
                    MediaItem.kind == kind,
                    ~exists().where(child.parent_id == MediaItem.id),
                )
            )
        )
        removed.extend(orphans)
    if orphans:
        await db.execute(delete(MediaItem).where(MediaItem.id.in_([item.id for item in orphans])))
    return removed
