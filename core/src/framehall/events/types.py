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

# Library and content events (WP-B9, WP-B10). Their data carries ids and
# codes only, never titles or file names.
# A library was created, changed or deleted, or its scan started or ended
# (to every signed-in socket); ``data``: ``library_id``, ``change``.
LIBRARY_UPDATED = "library.updated"
# Items were added, changed or removed (to sockets whose profile may see
# them); ``data``: ``library_id``, ``item_ids`` (at most 100), ``change``.
ITEMS_CHANGED = "items.changed"
# A profile's watch progress changed (to the account's sockets where that
# profile is active); ``data``: ``profile_id``, ``item_id``,
# ``position_seconds``, ``completed``.
PROGRESS_UPDATED = "progress.updated"
# An item went on or off a profile's watchlist (to the account's sockets where
# that profile is active); ``data``: ``profile_id``, ``item_id``, ``on_watchlist``.
WATCHLIST_UPDATED = "watchlist.updated"
# A playback session ended other than by its own player's stop (to the
# sign-in session that started it); ``data``: ``session_id``, ``reason``.
PLAYBACK_SESSION_ENDED = "playback.session.ended"
# An offline download of a profile was created or changed state (to the
# account's sockets where that profile is active); ``data``: ``download_id``,
# ``state``, ``progress``.
DOWNLOAD_UPDATED = "download.updated"
# The server settings changed (to every signed-in socket); ``data``:
# ``version``, ``settings`` (names of the settings whose value changed).
SETTINGS_UPDATED = "settings.updated"
# Background jobs changed (to every socket whose role has ``jobs.manage``);
# ``data``: ``jobs``, at most 100 of ``{id, type, queue, state, progress,
# cancel_requested, pause_requested}``.
JOBS_CHANGED = "jobs.changed"
