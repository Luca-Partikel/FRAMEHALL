"""Phase 1 flow, step 1: the first SUPERADMIN, created with the one-time setup token."""

from __future__ import annotations

from framehall_e2e.api import Account, expect
from framehall_e2e.flows import SetupRecord


def test_setup_creates_the_first_superadmin_exactly_once(
    first_setup: tuple[Account, SetupRecord],
) -> None:
    owner, record = first_setup

    assert record.required_before is True
    if record.token_file_mode is not None:
        assert record.token_file_mode == 0o600, oct(record.token_file_mode)

    expect(record.wrong_token, 403, "invalid_setup_token")

    created = record.created.json()
    assert created["user"]["role"] == "superadmin"
    assert created["user"]["password_change_required"] is False
    assert created["access_token"].startswith("fha_")
    assert created["refresh_token"].startswith("fhr_")
    # No cookies for an app sign-in.
    assert "set-cookie" not in record.created.headers

    expect(record.replay, 409, "setup_completed")
    assert record.required_after is False
    if record.token_file_exists_after is not None:
        assert record.token_file_exists_after is False, "the setup token file was not removed"

    me = expect(owner.call("GET", "/api/v1/auth/me"), 200)
    assert me["user"]["id"] == owner.user_id
    assert me["session"]["current"] is True
    # The first profile exists and is named after the account.
    profiles = expect(owner.call("GET", "/api/v1/profiles"), 200)["items"]
    assert [profile["display_name"] for profile in profiles] == [owner.username]
