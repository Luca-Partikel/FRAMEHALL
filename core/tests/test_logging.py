from __future__ import annotations

from framehall.logging import REDACTED, is_sensitive_key, redact_sensitive


def test_sensitive_keys() -> None:
    for key in ("password", "new_password", "access_token", "Authorization", "cookie", "pin"):
        assert is_sensitive_key(key), key
    for key in ("event", "user_id", "pinned", "spin", "path"):
        assert not is_sensitive_key(key), key


def test_redaction_is_recursive() -> None:
    event = {
        "event": "login",
        "password": "hunter2",
        "request": {"headers": {"authorization": "Bearer abc", "accept": "json"}},
        "attempts": [{"pin": "1234"}],
        "user": "luca",
    }
    result = redact_sensitive(None, "info", event)
    assert result["password"] == REDACTED
    assert result["request"]["headers"]["authorization"] == REDACTED
    assert result["request"]["headers"]["accept"] == "json"
    assert result["attempts"][0]["pin"] == REDACTED
    assert result["user"] == "luca"
    assert result["event"] == "login"
