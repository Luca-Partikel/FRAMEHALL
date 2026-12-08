"""The database roles of the worker, the transcoder, the metadata worker and the
subscription cycle (Security CONT-06, WR-1, WR-4).

Each role has exactly the grants its jobs need, sees and changes only its own
queues and their job types, adds only those plus the types it queues for
another queue, and can do nothing a compromised FFmpeg, FFprobe or provider
parser would want: no accounts, sessions or audit, no creators on jobs, no
programs. The job tests run every job with its queue's role (tests/job_roles.py).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from framehall.db.registry import load_models
from framehall.db.roles import (
    METADATA_ROLE,
    SUBSCRIPTIONS_ROLE,
    TRANSCODER_ROLE,
    WORKER_ROLE,
    restricted_roles,
    role_problems,
)
from framehall.events.hints import JOBS_QUEUED_ELSEWHERE
from framehall.jobs.registry import load_job_types
from tests.conftest import RoleEngine

ROLES = (WORKER_ROLE, TRANSCODER_ROLE, METADATA_ROLE, SUBSCRIPTIONS_ROLE)
S, INS, U, D = "SELECT", "INSERT", "UPDATE", "DELETE"
JOBS = {("jobs", S), ("jobs", INS), ("jobs", D), ("job_events", S), ("job_events", INS)}

# Every table privilege of each role. A migration that grants more adds it here.
EXPECTED_TABLES = {
    WORKER_ROLE: JOBS
    | {("libraries", S), ("library_roots", S)}
    | {
        (table, privilege)
        for table in ("media_items", "media_versions", "media_version_keyframes", "item_artwork")
        for privilege in (S, INS, U, D)
    },
    TRANSCODER_ROLE: JOBS
    | {
        (table, S)
        for table in (
            "library_roots",
            "media_items",
            "media_versions",
            "playback_sessions",
            "offline_downloads",
        )
    },
    METADATA_ROLE: JOBS
    | {
        ("media_items", S),
        ("item_artwork", S),
        ("item_artwork", INS),
        ("people", S),
        ("people", INS),
    }
    | {(table, p) for table in ("item_people", "item_ratings") for p in (S, INS, D)},
    SUBSCRIPTIONS_ROLE: JOBS
    | {
        (table, S)
        for table in (
            "libraries",
            "library_roots",
            "source_providers",
            "source_import_roots",
            "source_subscriptions",
        )
    }
    | {("source_subscription_items", p) for p in (S, INS, U, D)}
    | {("source_downloads", S), ("source_downloads", INS), ("audit_events", INS)},
}

JOB_COLUMNS = {
    "state",
    "attempts",
    "run_after",
    "lease_owner",
    "lease_expires_at",
    "interruption",
    "progress",
    "result",
    "error",
    "started_at",
    "finished_at",
    "updated_at",
}


def _columns(table: str, privilege: str, *columns: str) -> set[tuple[str, str, str]]:
    return {(table, column, privilege) for column in columns}


# Column privileges on top of the table privileges.
EXPECTED_COLUMNS = {
    WORKER_ROLE: _columns("jobs", U, *JOB_COLUMNS)
    | _columns(
        "libraries",
        U,
        "scan_state",
        "scan_job_id",
        "scan_again",
        "scan_started_at",
        "scan_finished_at",
        "updated_at",
    )
    | _columns("library_roots", U, "problem", "remove_if_empty_job_id"),
    TRANSCODER_ROLE: _columns("jobs", U, *JOB_COLUMNS)
    | _columns("playback_sessions", U, "state", "ended_reason", "ended_at", "error_code")
    | _columns("playback_sessions", U, "video_encoder")
    | _columns(
        "offline_downloads",
        U,
        "state",
        "progress",
        "copy_size_bytes",
        "copy_etag",
        "error_code",
        "expires_at",
        "updated_at",
    )
    | _columns("auth_sessions", S, "id", "profile_id", "revoked_at", "expires_at")
    | _columns("auth_sessions", S, "refresh_expires_at"),
    METADATA_ROLE: _columns("jobs", U, *JOB_COLUMNS)
    | _columns(
        "media_items",
        U,
        "title",
        "sort_title",
        "original_title",
        "year",
        "release_date",
        "overview",
        "tagline",
        "runtime_minutes",
        "genres",
        "studios",
        "certification",
        "age_rating",
        "external_ids",
        "metadata_state",
        "metadata_provider",
        "metadata_provider_id",
        "metadata_checked_at",
        "metadata_refreshed_at",
        "match_candidates",
        "updated_at",
    )
    | _columns(
        "item_artwork",
        U,
        "source",
        "source_url",
        "file_name",
        "content_type",
        "size_bytes",
        "version",
        "updated_at",
    )
    | _columns(
        "people",
        U,
        "name",
        "image_file",
        "image_content_type",
        "image_source_url",
        "image_version",
        "updated_at",
    ),
    SUBSCRIPTIONS_ROLE: _columns("jobs", U, *JOB_COLUMNS)
    | _columns(
        "source_subscriptions",
        U,
        "title",
        "enabled",
        "paused_reason",
        "checks",
        "failures",
        "next_check_at",
        "last_checked_at",
        "last_error",
        "job_id",
        "job_action",
        "updated_at",
    )
    | _columns("users", S, "id", "role", "disabled_at")
    | _columns("audit_events", S, "created_at"),
}

# The queues and job types each role writes, and what it adds to other queues.
OWN = {
    WORKER_ROLE: {("media", "library.keyframes"), ("media", "library.scan")},
    TRANSCODER_ROLE: {
        ("copies", "media.download"),
        ("transcode", "media.download.sweep"),
        ("transcode", "media.stream"),
        ("transcode", "media.stream.sweep"),
        ("transcode", "media.subtitles"),
    },
    METADATA_ROLE: {("metadata", "library.metadata")},
    SUBSCRIPTIONS_ROLE: {("default", "sources.subscriptions")},
}
ADDS = {
    WORKER_ROLE: {("metadata", "library.metadata")},
    TRANSCODER_ROLE: set(),
    METADATA_ROLE: set(),
    SUBSCRIPTIONS_ROLE: {
        ("sources", "sources.download"),
        ("sources", "sources.monitor"),
        ("sources", "sources.tick"),
    },
}


def test_core_accepts_announcements_of_exactly_the_jobs_a_queue_adds_elsewhere() -> None:
    """A job announces jobs it queued on other queues on its own queue's hint
    channel; Core takes them there for the types its role may add."""
    expected = {
        queue: ADDS[role] for role, owned in OWN.items() if ADDS[role] for queue, _ in owned
    }
    assert {
        queue: {(other, name) for other, names in elsewhere.items() for name in names}
        for queue, elsewhere in JOBS_QUEUED_ELSEWHERE.items()
    } == expected


async def _table_privileges(connection: AsyncConnection, role: str) -> set[tuple[str, str]]:
    rows = await connection.execute(
        text(
            """
            SELECT c.relname, p.privilege
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            CROSS JOIN unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE',
                                    'REFERENCES', 'TRIGGER']) AS p(privilege)
            WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'S')
              AND has_table_privilege(:role, c.oid, p.privilege)
            """
        ),
        {"role": role},
    )
    return {(table, privilege) for table, privilege in rows}


async def _column_privileges(connection: AsyncConnection, role: str) -> set[tuple[str, str, str]]:
    rows = await connection.execute(
        text(
            """
            SELECT c.relname, a.attname, p.privilege
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
            CROSS JOIN unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'REFERENCES']) AS p(privilege)
            WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm')
              AND has_column_privilege(:role, c.oid, a.attnum, p.privilege)
              AND NOT has_table_privilege(:role, c.oid, p.privilege)
            """
        ),
        {"role": role},
    )
    return {(table, column, privilege) for table, column, privilege in rows}


@pytest.mark.parametrize("role", ROLES)
async def test_the_role_has_exactly_its_grants(db_engine: AsyncEngine, role: str) -> None:
    async with db_engine.connect() as connection:
        assert await _table_privileges(connection, role) == EXPECTED_TABLES[role]
        assert await _column_privileges(connection, role) == EXPECTED_COLUMNS[role]
        assert await role_problems(connection, role) == []
        attributes = await connection.execute(
            text(
                "SELECT rolsuper, rolcreaterole, rolcreatedb, rolbypassrls, rolreplication "
                "FROM pg_roles WHERE rolname = :role"
            ),
            {"role": role},
        )
        assert attributes.one() == (False, False, False, False, False)


@pytest.mark.parametrize("role", restricted_roles())
async def test_a_role_that_updates_a_table_may_set_what_every_update_sets(
    db_engine: AsyncEngine, role: str
) -> None:
    """The ORM sets ``updated_at`` (``onupdate``) on every change of a row, so
    a role with column grants for UPDATE needs that column too, or each of its
    updates fails: the metadata job stopped at the first person it changed."""
    set_on_update = {
        table.name: {column.name for column in table.columns if column.onupdate is not None}
        for table in load_models().tables.values()
    }
    async with db_engine.connect() as connection:
        granted: dict[str, set[str]] = {}
        for table, column, privilege in await _column_privileges(connection, role):
            if privilege == U:
                granted.setdefault(table, set()).add(column)
    assert granted, f"{role} updates no table column by column"
    missing = {
        table: sorted(set_on_update.get(table, set()) - columns)
        for table, columns in granted.items()
        if set_on_update.get(table, set()) - columns
    }
    assert missing == {}


def test_every_registered_job_type_belongs_to_one_role() -> None:
    """A new job type needs a migration that adds it to its role's policies."""
    registered = {(job_type.queue, job_type.name) for job_type in load_job_types()}
    owned = set().union(*OWN.values())
    assert registered - owned == {
        (queue, name) for queue, name in registered if queue == "sources"
    }  # the downloader's (tests/library/test_downloader_role.py)
    assert owned <= registered


async def _insert_job(
    connection: AsyncConnection,
    queue: str,
    job_type: str,
    *,
    created_by: uuid.UUID | None = None,
) -> uuid.UUID:
    job_id = uuid.uuid4()
    await connection.execute(
        text(
            "INSERT INTO jobs (id, type, queue, state, priority, payload, max_attempts, "
            "created_by_user_id) VALUES (:id, :type, :queue, 'queued', 0, "
            '\'{"secret": "payload"}\', 1, :creator)'
        ),
        {"id": job_id, "type": job_type, "queue": queue, "creator": created_by},
    )
    return job_id


@pytest.mark.parametrize("role", ROLES)
async def test_the_role_adds_exactly_its_job_types(role_engine: RoleEngine, role: str) -> None:
    """Every registered type on every queue: allowed only where the role runs it
    or queues it for another queue (Security PJ-1, WR-4)."""
    engine = await role_engine(role)
    queues = {job_type.queue for job_type in load_job_types()}
    for job_type in load_job_types():
        for queue in sorted(queues):
            async with engine.connect() as connection:
                insert = _insert_job(connection, queue, job_type.name)
                if (queue, job_type.name) in OWN[role] | ADDS[role]:
                    await insert
                else:
                    with pytest.raises(ProgrammingError, match="row-level security"):
                        await insert


@pytest.mark.parametrize("role", ROLES)
async def test_the_role_sees_and_changes_only_its_own_jobs(
    db_engine: AsyncEngine, role_engine: RoleEngine, role: str
) -> None:
    """No reading other queues' payloads, no cancelling or pausing their jobs,
    no moving a job to another queue or type."""
    async with db_engine.begin() as connection:
        await connection.execute(text("DELETE FROM jobs"))
        everyone = {
            (queue, name): await _insert_job(connection, queue, name)
            for queue, name in set().union(*OWN.values(), *ADDS.values())
            | {("sources", "sources.lookup")}
        }
    engine = await role_engine(role)
    own = {everyone[key] for key in OWN[role]}
    added = {everyone[key] for key in ADDS[role]}
    async with engine.connect() as connection:
        assert set(await connection.scalars(text("SELECT id FROM jobs"))) == own | added
        for key, job_id in everyone.items():
            changed = await connection.execute(
                text("UPDATE jobs SET run_after = run_after WHERE id = :id"), {"id": job_id}
            )
            assert changed.rowcount == (1 if key in OWN[role] else 0)
            deleted = await connection.execute(
                text("DELETE FROM jobs WHERE id = :id"), {"id": job_id}
            )
            assert deleted.rowcount == (1 if key in OWN[role] else 0)
        await connection.rollback()
    queue, name = sorted(OWN[role])[0]
    for change in ("queue = 'sources'", "type = 'sources.download'"):
        async with engine.connect() as connection:
            with pytest.raises(ProgrammingError, match="permission denied"):
                await connection.execute(
                    text(f"UPDATE jobs SET {change} WHERE id = :id"),  # noqa: S608 - fixed
                    {"id": everyone[(queue, name)]},
                )


@pytest.mark.parametrize("role", ROLES)
async def test_the_role_cannot_name_a_job_s_creator(
    db_engine: AsyncEngine, role_engine: RoleEngine, role: str
) -> None:
    """Security WR-1: the creator the jobs view shows was stored by Core."""
    async with db_engine.connect() as connection:
        user = await connection.scalar(
            text(
                "INSERT INTO users (id, username, role, password_hash) "
                "VALUES (:id, :name, 'superadmin', '$argon2id$x') RETURNING id"
            ),
            {"id": uuid.uuid4(), "name": f"creator_{uuid.uuid4().hex[:8]}"},
        )
        await connection.commit()
    engine = await role_engine(role)
    queue, name = sorted(OWN[role])[0]
    async with engine.connect() as connection:
        with pytest.raises(ProgrammingError, match="row-level security"):
            await _insert_job(connection, queue, name, created_by=user)
    async with engine.connect() as connection:
        own = await _insert_job(connection, queue, name)
        await connection.commit()
    async with engine.connect() as connection:
        with pytest.raises(ProgrammingError, match="permission denied"):
            await connection.execute(
                text("UPDATE jobs SET created_by_user_id = :user WHERE id = :id"),
                {"user": user, "id": own},
            )


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize(
    "statement",
    [
        "SELECT password_hash FROM users",
        "SELECT username FROM users",
        "SELECT refresh_token_hash FROM auth_sessions",
        "SELECT access_token_hash FROM auth_sessions",
        "SELECT ip_address FROM auth_sessions",
        "SELECT csrf_token_hash FROM auth_sessions",
        "SELECT pin_hash FROM profiles",
        "SELECT details FROM audit_events",
        "SELECT id FROM auth_rotated_refresh_tokens",
        "SELECT id FROM server_instance",
        "SELECT position_seconds FROM watch_progress",
        "INSERT INTO users (id, username, role, password_hash) "
        "VALUES (gen_random_uuid(), 'mallory', 'superadmin', 'x')",
        "UPDATE users SET role = 'superadmin' WHERE false",
        "DELETE FROM audit_events WHERE false",
        "UPDATE server_settings SET updated_at = now() WHERE false",
    ],
)
async def test_the_role_cannot_touch_accounts_sessions_or_audit(
    role_engine: RoleEngine, role: str, statement: str
) -> None:
    engine = await role_engine(role)
    async with engine.connect() as connection:
        with pytest.raises(ProgrammingError, match="permission denied"):
            await connection.execute(text(statement))


@pytest.mark.parametrize("role", ROLES)
async def test_the_role_cannot_run_programs_or_change_roles(
    role_engine: RoleEngine, role: str
) -> None:
    engine = await role_engine(role)
    for statement in (
        "COPY (SELECT 1) TO PROGRAM 'id'",
        "COPY jobs FROM PROGRAM 'id'",
        f"ALTER ROLE {role} SUPERUSER",
        "CREATE ROLE mallory LOGIN",
        "SET ROLE framehall",
        "CREATE TABLE mallory (id int)",
    ):
        async with engine.connect() as connection:
            with pytest.raises(DBAPIError, match=r"permission denied|must be superuser|privileges"):
                await connection.execute(text(statement))


async def test_the_cycle_adds_downloads_only_for_its_subscriptions(
    role_engine: RoleEngine,
) -> None:
    """A download the cycle adds names an enabled subscription and its owner."""
    engine = await role_engine(SUBSCRIPTIONS_ROLE)
    async with engine.connect() as connection:
        with pytest.raises(ProgrammingError, match="row-level security"):
            await connection.execute(
                text(
                    "INSERT INTO source_downloads (id, provider_id, external_id, state, "
                    "created_by_user_id, subscription_id) VALUES (gen_random_uuid(), "
                    "'youtube', 'x', 'queued', NULL, NULL)"
                )
            )


@pytest.mark.parametrize(
    ("action", "actor", "target_type", "allowed"),
    [
        ("source.subscription.paused", False, "source_subscription", True),
        ("source.subscription.paused", True, "source_subscription", False),
        ("source.subscription.paused", False, "user", False),
        ("user.created", False, "user", False),
        ("source.download.created", True, "source_download", False),  # not its download
    ],
)
async def test_the_cycle_writes_only_its_own_audit_entries(
    db_engine: AsyncEngine,
    role_engine: RoleEngine,
    action: str,
    actor: bool,
    target_type: str,
    allowed: bool,
) -> None:
    engine = await role_engine(SUBSCRIPTIONS_ROLE)
    entry = uuid.uuid4()
    async with engine.connect() as connection:
        insert = connection.execute(
            text(
                "INSERT INTO audit_events (id, action, actor_user_id, target_type, target_id) "
                "VALUES (:id, :action, :actor, :target_type, :target)"
            ),
            {
                "id": entry,
                "action": action,
                "actor": uuid.uuid4() if actor else None,
                "target_type": target_type,
                "target": uuid.uuid4(),
            },
        )
        if allowed:
            await insert
            await connection.commit()
        else:
            with pytest.raises(ProgrammingError, match="row-level security"):
                await insert
    if allowed:
        async with db_engine.begin() as connection:
            await connection.execute(text("DELETE FROM audit_events WHERE id = :id"), {"id": entry})
