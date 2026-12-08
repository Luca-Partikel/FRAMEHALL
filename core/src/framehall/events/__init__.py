"""Server events: a Redis event bus and the ``/api/v1/events`` WebSocket (WP-B6).

Modules announce changes with ``publish_after_commit(db, Event(...))``; the
event goes out once the transaction commits, to the sockets its
``Audience`` allows.
"""

from framehall.events.bus import Audience, Event, publish_after_commit

__all__ = ["Audience", "Event", "publish_after_commit"]
