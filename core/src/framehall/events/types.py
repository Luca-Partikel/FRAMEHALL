"""Event types sent on ``/api/v1/events`` (each one is documented in docs/API.md)."""

from __future__ import annotations

# The socket is authenticated; ``data``: ``user_id``, ``profile_id``.
AUTH_OK = "auth.ok"
# The session of the socket ended; the server closes the socket after it.
# ``data``: ``reason`` (a ``SessionRevocationReason`` or ``account_deleted``).
SESSION_REVOKED = "session.revoked"
# The account's role changed; ``data``: ``user_id``.
ACCOUNT_UPDATED = "account.updated"
# This session selected a profile; ``data``: ``profile_id``.
PROFILE_SELECTED = "profile.selected"
# A profile of the account was created, changed, deleted, got or lost a PIN,
# or was locked; ``data``: ``user_id``, ``profile_id``, ``change``.
PROFILES_CHANGED = "profiles.changed"
# An account was created, changed or deleted (to holders of ``users.read``);
# ``data``: ``user_id``, ``change``.
USERS_CHANGED = "users.changed"

# Events after which a socket re-reads its session, role and profile before
# delivering them, so that the event and later ones meet the new state.
REFRESHING = frozenset({ACCOUNT_UPDATED, PROFILE_SELECTED, PROFILES_CHANGED})
