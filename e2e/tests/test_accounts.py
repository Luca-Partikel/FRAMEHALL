"""Phase 1 flow: sign-in and accounts (WP-B2, WP-B3) through the running stack."""

from __future__ import annotations

from framehall_e2e.api import Account, Device, expect, new_password, new_username
from framehall_e2e.events import EventSocket
from framehall_e2e.flows import create_account
from framehall_e2e.stack import Stack


def test_new_account_must_replace_its_temporary_password(stack: Stack, owner: Account) -> None:
    username = new_username()
    temporary = new_password()
    permanent = new_password()
    stack.secrets.extend([temporary, permanent])

    created = expect(
        owner.call("POST", "/api/v1/users", json={"username": username, "password": temporary}),
        201,
    )
    assert created["role"] == "user"
    assert created["password_change_required"] is True

    device = Device(stack.base_url)
    login = device.login(username, temporary)
    expect(login, 200)
    first = Account.from_login(device, temporary, login)
    stack.secrets.extend(first.credentials)
    assert expect(first.call("GET", "/api/v1/auth/me"), 200)["user"]["password_change_required"]
    # Everything except /auth/me, sign-out and the password change is closed.
    expect(first.call("GET", "/api/v1/profiles"), 403, "password_change_required")

    expect(
        first.call(
            "POST",
            "/api/v1/auth/password",
            json={"current_password": temporary, "new_password": permanent},
        ),
        204,
    )
    # The session that changed the password goes on; the account is usable now.
    profiles = expect(first.call("GET", "/api/v1/profiles"), 200)["items"]
    assert [profile["display_name"] for profile in profiles] == [username]

    expect(device.login(username, temporary), 401, "invalid_credentials")
    expect(device.login(username, permanent), 200)


def test_wrong_password_and_unknown_account_get_the_same_answer(
    stack: Stack, owner: Account
) -> None:
    device = Device(stack.base_url)
    wrong_password = device.login(owner.username, new_password())
    unknown_account = device.login(new_username("nobody"), new_password())

    for response in (wrong_password, unknown_account):
        expect(response, 401, "invalid_credentials")
    assert wrong_password.json()["detail"] == unknown_account.json()["detail"]
    assert wrong_password.json()["title"] == unknown_account.json()["title"]


def test_session_list_shows_the_address_the_proxy_reported(managed: Stack, owner: Account) -> None:
    # Managed only: the harness configured itself as the trusted proxy.
    account = create_account(managed, owner)
    sessions = expect(account.call("GET", "/api/v1/auth/sessions"), 200)["items"]
    current = [session for session in sessions if session["current"]]
    assert len(current) == 1
    assert current[0]["id"] == account.session_id
    assert current[0]["ip_address"] == account.device.address


def test_roles_limit_who_manages_accounts(stack: Stack, owner: Account) -> None:
    user = create_account(stack, owner)
    expect(user.call("GET", "/api/v1/users"), 403, "permission_denied")
    expect(
        user.call(
            "POST", "/api/v1/users", json={"username": new_username(), "password": new_password()}
        ),
        403,
        "permission_denied",
    )

    admin = create_account(stack, owner, role="admin")
    # An ADMIN manages USER accounts, but never creates administrators.
    expect(admin.call("GET", f"/api/v1/users/{user.user_id}"), 200)
    expect(
        admin.call(
            "POST",
            "/api/v1/users",
            json={"username": new_username(), "password": new_password(), "role": "superadmin"},
        ),
        403,
        "role_not_assignable",
    )
    expect(
        admin.call("PATCH", f"/api/v1/users/{owner.user_id}", json={"disabled": True}),
        403,
        "cannot_manage_user",
    )


def test_disabling_an_account_ends_its_sessions_and_sockets(stack: Stack, owner: Account) -> None:
    user = create_account(stack, owner)
    with (
        EventSocket(stack.base_url) as user_socket,
        EventSocket(stack.base_url) as owner_socket,
    ):
        user_socket.authenticate(token=user.access_token)
        owner_socket.authenticate(token=owner.access_token)

        expect(owner.call("PATCH", f"/api/v1/users/{user.user_id}", json={"disabled": True}), 200)

        revoked = user_socket.wait_for("session.revoked")
        assert revoked["data"]["reason"] == "user_disabled"
        assert user_socket.wait_closed() == (4401, "session_revoked")
        changed = owner_socket.wait_for("users.changed")
        assert changed["data"] == {"user_id": user.user_id, "change": "updated"}

    expect(user.call("GET", "/api/v1/auth/me"), 401)
    expect(user.device.login(user.username, user.password), 403, "account_disabled")
