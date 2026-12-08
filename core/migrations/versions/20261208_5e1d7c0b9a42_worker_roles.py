"""Own database roles for the worker, the transcoder, the metadata worker and
the subscription cycle (Security CONT-06).

They used to connect as the tables' owner, the bundled PostgreSQL's
superuser, while running FFprobe, FFmpeg and provider parsers on hostile
input. Each now connects as its own role with grants on the tables its jobs
use (docs/DATABASE.md, "Database roles"):

- ``framehall_worker``: the ``media`` queue (library scans, keyframes);
- ``framehall_transcoder``: the ``transcode`` and ``copies`` queues;
- ``framehall_metadata``: the ``metadata`` queue;
- ``framehall_subscriptions``: the ``default`` queue, the Source Manager's
  subscription cycle, in a service of its own.

Row-level security on ``jobs`` and ``job_events`` limits each role to its own
queues and the job types declared on them (as PJ-1 for the downloader), plus
the types it queues for another queue, named below. None of them may set a
job's creator (Security WR-1) or add jobs to ``sources`` except the
subscription cycle's monitor and download jobs (WR-4). ``source_downloads``
and ``audit_events`` get row-level security for the subscription cycle: a
download it adds names an enabled subscription and that subscription's owner,
and the only audit entries it writes are ``source.subscription.paused``,
without an actor, and ``source.download.created`` for such a download, in
the owner's name. The downloader keeps every row of ``source_downloads`` it
had.

Revision ID: 5e1d7c0b9a42
Revises: 0931165289b8
Create Date: 2026-12-08 18:45:00.000000
"""

from collections.abc import Sequence

from alembic import op

from framehall.db import roles

revision: str = "5e1d7c0b9a42"
down_revision: str | None = "0931165289b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

WORKER = "framehall_worker"
TRANSCODER = "framehall_transcoder"
METADATA = "framehall_metadata"
SUBSCRIPTIONS = "framehall_subscriptions"
DOWNLOADER = "framehall_downloader"
NEW_ROLES = (WORKER, TRANSCODER, METADATA, SUBSCRIPTIONS)

# What job processing writes on jobs (framehall.jobs.service, .worker): never
# the type, queue, payload, priority or creator of a job.
JOB_COLUMNS = (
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
)

# Each role's queues with the job types declared on them, and the types it
# queues on other queues.
OWN = {
    WORKER: {"media": ("library.keyframes", "library.scan")},
    TRANSCODER: {
        "copies": ("media.download",),
        "transcode": (
            "media.download.sweep",
            "media.stream",
            "media.stream.sweep",
            "media.subtitles",
        ),
    },
    METADATA: {"metadata": ("library.metadata",)},
    SUBSCRIPTIONS: {"default": ("sources.subscriptions",)},
}
ADDS = {
    WORKER: {"metadata": ("library.metadata",)},
    TRANSCODER: {},
    METADATA: {},
    SUBSCRIPTIONS: {"sources": ("sources.download", "sources.monitor", "sources.tick")},
}

# Table privileges and column privileges per role.
TABLES: dict[str, tuple[tuple[str, tuple[str, ...]], ...]] = {
    WORKER: (
        ("jobs", ("SELECT", "INSERT", "DELETE")),
        ("job_events", ("SELECT", "INSERT")),
        ("libraries", ("SELECT",)),
        ("library_roots", ("SELECT",)),
        ("media_items", ("SELECT", "INSERT", "UPDATE", "DELETE")),
        ("media_versions", ("SELECT", "INSERT", "UPDATE", "DELETE")),
        ("media_version_keyframes", ("SELECT", "INSERT", "UPDATE", "DELETE")),
        ("item_artwork", ("SELECT", "INSERT", "UPDATE", "DELETE")),
    ),
    TRANSCODER: (
        ("jobs", ("SELECT", "INSERT", "DELETE")),
        ("job_events", ("SELECT", "INSERT")),
        ("library_roots", ("SELECT",)),
        ("media_items", ("SELECT",)),
        ("media_versions", ("SELECT",)),
        ("playback_sessions", ("SELECT",)),
        ("offline_downloads", ("SELECT",)),
    ),
    METADATA: (
        ("jobs", ("SELECT", "INSERT", "DELETE")),
        ("job_events", ("SELECT", "INSERT")),
        ("media_items", ("SELECT",)),
        ("item_artwork", ("SELECT", "INSERT")),
        ("people", ("SELECT", "INSERT")),
        ("item_people", ("SELECT", "INSERT", "DELETE")),
        ("item_ratings", ("SELECT", "INSERT", "DELETE")),
    ),
    SUBSCRIPTIONS: (
        ("jobs", ("SELECT", "INSERT", "DELETE")),
        ("job_events", ("SELECT", "INSERT")),
        ("libraries", ("SELECT",)),
        ("library_roots", ("SELECT",)),
        ("source_providers", ("SELECT",)),
        ("source_import_roots", ("SELECT",)),
        ("source_subscriptions", ("SELECT",)),
        ("source_subscription_items", ("SELECT", "INSERT", "UPDATE", "DELETE")),
        ("source_downloads", ("SELECT", "INSERT")),
        ("audit_events", ("INSERT",)),
    ),
}
COLUMNS: dict[str, tuple[tuple[str, str, tuple[str, ...]], ...]] = {
    WORKER: (
        ("jobs", "UPDATE", JOB_COLUMNS),
        (
            "libraries",
            "UPDATE",
            (
                "scan_state",
                "scan_job_id",
                "scan_again",
                "scan_started_at",
                "scan_finished_at",
                "updated_at",
            ),
        ),
    ),
    TRANSCODER: (
        ("jobs", "UPDATE", JOB_COLUMNS),
        (
            "playback_sessions",
            "UPDATE",
            ("state", "ended_reason", "ended_at", "error_code", "video_encoder"),
        ),
        (
            "offline_downloads",
            "UPDATE",
            (
                "state",
                "progress",
                "copy_size_bytes",
                "copy_etag",
                "error_code",
                "expires_at",
                "updated_at",
            ),
        ),
        # The stale-session sweep: whether a sign-in session ended or switched
        # profile. No token, client or address column.
        (
            "auth_sessions",
            "SELECT",
            ("id", "profile_id", "revoked_at", "expires_at", "refresh_expires_at"),
        ),
    ),
    METADATA: (
        ("jobs", "UPDATE", JOB_COLUMNS),
        (
            "media_items",
            "UPDATE",
            (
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
            ),
        ),
        (
            "item_artwork",
            "UPDATE",
            (
                "source",
                "source_url",
                "file_name",
                "content_type",
                "size_bytes",
                "version",
                "updated_at",
            ),
        ),
        (
            "people",
            "UPDATE",
            ("name", "image_file", "image_content_type", "image_source_url", "image_version"),
        ),
    ),
    SUBSCRIPTIONS: (
        ("jobs", "UPDATE", JOB_COLUMNS),
        (
            "source_subscriptions",
            "UPDATE",
            (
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
            ),
        ),
        (
            "source_downloads",
            "UPDATE",
            ("state", "attempts", "job_id", "started_at", "deadline_at"),
        ),
        # SUB-1: whether a subscription's owner may still run it.
        ("users", "SELECT", ("id", "role", "disabled_at")),
        ("audit_events", "SELECT", ("created_at",)),
    ),
}

PREFIX = {
    WORKER: "worker",
    TRANSCODER: "transcoder",
    METADATA: "metadata",
    SUBSCRIPTIONS: "subscriptions",
}
OF_A_VISIBLE_JOB = "EXISTS (SELECT FROM jobs WHERE jobs.id = job_events.job_id)"
NO_CREATOR = "created_by_user_id IS NULL"


def _types(queues: dict[str, tuple[str, ...]]) -> str:
    parts = [
        "(queue = '{}' AND type IN ({}))".format(
            queue, ", ".join(f"'{name}'" for name in sorted(types))
        )
        for queue, types in sorted(queues.items())
    ]
    return "(" + " OR ".join(parts) + ")" if parts else "false"


def _job_policies(role: str) -> list[tuple[str, str, str, str]]:
    own = _types(OWN[role])
    seen = _types({**OWN[role], **ADDS[role]}) if ADDS[role] else own
    prefix = PREFIX[role]
    return [
        ("jobs", f"{prefix}_reads", "SELECT", f"USING ({seen})"),
        ("jobs", f"{prefix}_adds", "INSERT", f"WITH CHECK ({seen} AND {NO_CREATOR})"),
        ("jobs", f"{prefix}_changes", "UPDATE", f"USING ({own}) WITH CHECK ({own})"),
        ("jobs", f"{prefix}_deletes", "DELETE", f"USING ({own})"),
        ("job_events", f"{prefix}_reads", "SELECT", f"USING ({OF_A_VISIBLE_JOB})"),
        ("job_events", f"{prefix}_adds", "INSERT", f"WITH CHECK ({OF_A_VISIBLE_JOB})"),
    ]


# A download the cycle adds belongs to an enabled subscription and its owner.
OF_AN_ENABLED_SUBSCRIPTION = (
    "subscription_id IS NOT NULL AND EXISTS (SELECT FROM source_subscriptions s "
    "WHERE s.id = source_downloads.subscription_id AND s.enabled "
    "AND s.user_id IS NOT DISTINCT FROM source_downloads.created_by_user_id)"
)
# The two audit entries the cycle writes: a subscription it paused (no actor),
# and a download it created for a subscription, in its owner's name. Inserting
# returns created_at, so the role reads that column of these entries.
AUDITED = "action IN ('source.subscription.paused', 'source.download.created')"
PAUSED = (
    "(action = 'source.subscription.paused' AND actor_user_id IS NULL "
    "AND target_type = 'source_subscription')"
)
DOWNLOAD_CREATED = (
    "(action = 'source.download.created' AND target_type = 'source_download' "
    "AND EXISTS (SELECT FROM source_downloads d "
    "JOIN source_subscriptions s ON s.id = d.subscription_id "
    "WHERE d.id = audit_events.target_id AND s.user_id = audit_events.actor_user_id))"
)
OTHER_POLICIES = (
    ("source_downloads", "downloader_reads", DOWNLOADER, "SELECT", "USING (true)"),
    ("source_downloads", "downloader_changes", DOWNLOADER, "UPDATE", "USING (true)"),
    ("source_downloads", "subscriptions_reads", SUBSCRIPTIONS, "SELECT", "USING (true)"),
    (
        "source_downloads",
        "subscriptions_adds",
        SUBSCRIPTIONS,
        "INSERT",
        f"WITH CHECK ({OF_AN_ENABLED_SUBSCRIPTION})",
    ),
    ("source_downloads", "subscriptions_changes", SUBSCRIPTIONS, "UPDATE", "USING (true)"),
    (
        "audit_events",
        "subscriptions_reads",
        SUBSCRIPTIONS,
        "SELECT",
        f"USING ({AUDITED})",
    ),
    (
        "audit_events",
        "subscriptions_adds",
        SUBSCRIPTIONS,
        "INSERT",
        f"WITH CHECK ({PAUSED} OR {DOWNLOAD_CREATED})",
    ),
)
ROW_SECURITY_TABLES = ("source_downloads", "audit_events")


def upgrade() -> None:
    for role in NEW_ROLES:
        for table, privileges in TABLES[role]:
            roles.grant_to(role, table, *privileges)
        for table, privilege, columns in COLUMNS[role]:
            roles.grant_columns_to(role, table, privilege, *columns)
        for table, name, command, condition in _job_policies(role):
            op.execute(f"CREATE POLICY {name} ON {table} FOR {command} TO {role} {condition}")
    for table in ROW_SECURITY_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    for table, name, role, command, condition in OTHER_POLICIES:
        op.execute(f"CREATE POLICY {name} ON {table} FOR {command} TO {role} {condition}")


def downgrade() -> None:
    for table, name, _, _, _ in reversed(OTHER_POLICIES):
        op.execute(f"DROP POLICY IF EXISTS {name} ON {table}")
    for table in reversed(ROW_SECURITY_TABLES):
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    for role in reversed(NEW_ROLES):
        for table, name, _, _ in reversed(_job_policies(role)):
            op.execute(f"DROP POLICY IF EXISTS {name} ON {table}")
        tables = {table for table, _ in TABLES[role]} | {table for table, _, _ in COLUMNS[role]}
        for table in sorted(tables):
            roles.revoke_from(role, table)
        roles.revoke_database_from(role)
