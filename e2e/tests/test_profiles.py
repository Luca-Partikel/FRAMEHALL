"""Phase 1 flow: profiles, PINs and child restrictions (WP-B4) through the running stack."""

from __future__ import annotations

import secrets

from framehall_e2e.api import Account, expect
from framehall_e2e.events import EventSocket
from framehall_e2e.flows import create_account
from framehall_e2e.stack import Stack


def test_pin_protects_profile_selection(stack: Stack, owner: Account) -> None:
    user = create_account(stack, owner)
    profile = expect(
        user.call(
            "POST", "/api/v1/profiles", json={"display_name": f"Second {secrets.token_hex(3)}"}
        ),
        201,
    )
    pin_url = f"/api/v1/profiles/{profile['id']}/pin"
    select_url = f"/api/v1/profiles/{profile['id']}/select"

    with EventSocket(stack.base_url) as socket:
        socket.authenticate(token=user.access_token)

        expect(user.call("PUT", pin_url, json={"pin": "1234"}), 422, "weak_pin")
        # The password change in create_account counts as a recent password entry.
        expect(user.call("PUT", pin_url, json={"pin": "4826"}), 204)
        changed = socket.wait_for("profiles.changed")
        assert changed["data"] == {
            "user_id": user.user_id,
            "profile_id": profile["id"],
            "change": "pin_set",
        }

        expect(user.call("POST", select_url, json={}), 403, "pin_required")
        expect(user.call("POST", select_url, json={"pin": "4827"}), 403, "invalid_pin")
        selected = expect(user.call("POST", select_url, json={"pin": "4826"}), 200)
        assert selected["active"] is True
        assert selected["has_pin"] is True
        event = socket.wait_for("profile.selected")
        assert event["data"] == {"profile_id": profile["id"]}

    me = expect(user.call("GET", "/api/v1/auth/me"), 200)
    assert me["session"]["profile_id"] == profile["id"]


def test_child_profile_limits_the_session(stack: Stack, owner: Account) -> None:
    user = create_account(stack, owner)
    own = expect(user.call("GET", "/api/v1/profiles"), 200)["items"][0]

    # Only administrators set restrictions.
    expect(
        user.call(
            "PATCH", f"/api/v1/profiles/{own['id']}", json={"is_child": True, "max_age_rating": 6}
        ),
        403,
        "permission_denied",
    )
    child = expect(
        owner.call(
            "POST",
            f"/api/v1/users/{user.user_id}/profiles",
            json={"display_name": "Kids", "is_child": True, "max_age_rating": 6},
        ),
        201,
    )
    assert child["is_child"] is True
    assert child["max_age_rating"] == 6

    expect(user.call("POST", f"/api/v1/profiles/{child['id']}/select", json={}), 200)
    # A session with a child profile manages nothing; it can only switch profiles.
    expect(
        user.call("POST", "/api/v1/profiles", json={"display_name": "Mine"}),
        403,
        "child_profile_active",
    )
    expect(
        user.call("PATCH", f"/api/v1/profiles/{child['id']}", json={"max_age_rating": 18}),
        403,
        "child_profile_active",
    )
    expect(user.call("POST", f"/api/v1/profiles/{own['id']}/select", json={}), 200)
    expect(user.call("POST", "/api/v1/profiles", json={"display_name": "Mine"}), 201)
