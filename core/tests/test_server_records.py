"""Server identity and audit events."""

from __future__ import annotations

import ipaddress
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from framehall.db.ids import uuid7
from framehall.logging import REDACTED
from framehall.server.audit import audit_details, record_audit_event
from framehall.server.instance import ServerInstanceMissingError, get_server_id
from framehall.server.models import AuditEvent, ServerInstance
from framehall.users.models import User
from tests.db_helpers import assert_sql_violates, make_user

INSERT_AUDIT = (
    "INSERT INTO audit_events (id, action, target_type, target_id, details) "
    "VALUES (:id, :action, :target_type, :target_id, CAST(:details AS jsonb))"
)


def _audit_row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "id": uuid7(),
        "action": "user.created",
        "target_type": None,
        "target_id": None,
        "details": "{}",
    }
    row.update(overrides)
    return row


# --- server identity -----------------------------------------------------------------------


async def test_server_id_is_a_uuid7(db_session: AsyncSession) -> None:
    server_id = await get_server_id(db_session)
    assert server_id.version == 7
    assert server_id == await db_session.scalar(select(ServerInstance.id))


async def test_only_one_server_identity_can_exist(db_session: AsyncSession) -> None:
    await assert_sql_violates(
        db_session,
        "uq_server_instance_singleton",
        "INSERT INTO server_instance (id) VALUES (:id)",
        {"id": uuid7()},
    )
    await assert_sql_violates(
        db_session,
        "ck_server_instance_singleton",
        "INSERT INTO server_instance (id, singleton) VALUES (:id, false)",
        {"id": uuid7()},
    )


async def test_missing_server_identity_is_reported(db_session: AsyncSession) -> None:
    await db_session.execute(delete(ServerInstance))  # rolled back after the test
    with pytest.raises(ServerInstanceMissingError):
        await get_server_id(db_session)


# --- audit events --------------------------------------------------------------------------


async def test_audit_event_is_written_with_masked_details(db_session: AsyncSession) -> None:
    actor = await make_user(db_session, username="admin")
    target_id = uuid7()
    when = datetime(2026, 12, 8, 9, 30, tzinfo=UTC)
    event = record_audit_event(
        db_session,
        "user.password.changed",
        actor_user_id=actor.id,
        target_type="user",
        target_id=target_id,
        ip_address=ipaddress.ip_address("192.0.2.10"),
        request_id="req-1",
        details={
            "username": "anna",
            "new_password": "hunter2",
            "nested": {"refresh_token": "refresh-token-value", "count": 2},
            "changed_at": when,
            "session_id": target_id,
        },
    )
    await db_session.flush()

    stored = await db_session.scalar(select(AuditEvent).where(AuditEvent.id == event.id))
    assert stored is not None
    assert stored.id.version == 7
    assert stored.action == "user.password.changed"
    assert stored.actor_user_id == actor.id
    assert stored.target_type == "user"
    assert stored.target_id == target_id
    assert stored.ip_address == ipaddress.IPv4Address("192.0.2.10")
    assert stored.request_id == "req-1"
    assert stored.details == {
        "username": "anna",
        "new_password": REDACTED,
        "nested": {"refresh_token": REDACTED, "count": 2},
        "changed_at": "2026-12-08T09:30:00+00:00",
        "session_id": str(target_id),
    }
    raw = await db_session.scalar(
        text("SELECT details::text FROM audit_events WHERE id = :id"), {"id": event.id}
    )
    assert raw is not None
    assert "hunter2" not in raw
    assert "refresh-token-value" not in raw


async def test_audit_event_details_default_to_an_empty_object(db_session: AsyncSession) -> None:
    event = record_audit_event(db_session, "server.started")
    await db_session.flush()
    assert event.details == {}
    assert event.actor_user_id is None


async def test_audit_events_outlive_the_actor(db_session: AsyncSession) -> None:
    actor = await make_user(db_session, username="leaver")
    event = record_audit_event(db_session, "user.deleted", actor_user_id=actor.id)
    await db_session.flush()
    await db_session.execute(delete(User).where(User.id == actor.id))
    actor_id = await db_session.scalar(
        select(AuditEvent.actor_user_id).where(AuditEvent.id == event.id)
    )
    assert actor_id == actor.id


@pytest.mark.parametrize(
    "action", ["login", "User.created", "user..created", "user.created.", "1user.created", ""]
)
def test_malformed_actions_are_refused(action: str) -> None:
    with pytest.raises(ValueError, match="invalid audit action"):
        record_audit_event(_unused_session(), action)


def test_malformed_target_type_is_refused() -> None:
    with pytest.raises(ValueError, match="invalid audit target type"):
        record_audit_event(_unused_session(), "user.created", target_type="User Account")


def test_target_id_needs_a_target_type() -> None:
    with pytest.raises(ValueError, match="target type"):
        record_audit_event(_unused_session(), "user.created", target_id=uuid7())


def test_details_must_be_json() -> None:
    with pytest.raises(TypeError, match="set"):
        audit_details({"roles": {"admin"}})


@pytest.mark.parametrize(
    ("constraint", "overrides"),
    [
        ("ck_audit_events_action_format", {"action": "Login"}),
        ("ck_audit_events_target_type_format", {"target_type": "User"}),
        ("ck_audit_events_target_id_has_type", {"target_id": uuid.uuid4()}),
        ("ck_audit_events_details_is_object", {"details": "[1, 2]"}),
    ],
)
async def test_database_rejects_malformed_audit_events(
    db_session: AsyncSession, constraint: str, overrides: dict[str, object]
) -> None:
    await assert_sql_violates(db_session, constraint, INSERT_AUDIT, _audit_row(**overrides))


def _unused_session() -> AsyncSession:
    """Validation fails before the session is touched."""
    return AsyncSession()
