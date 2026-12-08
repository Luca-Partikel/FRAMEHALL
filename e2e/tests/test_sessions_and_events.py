"""Phase 1 flow: token rotation, browser sessions and the events socket (WP-B2, WP-B6)."""

from __future__ import annotations

from http.cookies import SimpleCookie

import pytest
from websockets.exceptions import InvalidStatus

from framehall_e2e.api import APP_DEVICE, Account, Device, expect
from framehall_e2e.events import EventSocket
from framehall_e2e.flows import create_account
from framehall_e2e.stack import Stack


def test_refresh_rotates_tokens_and_reuse_ends_the_session(stack: Stack, owner: Account) -> None:
    user = create_account(stack, owner)
    with EventSocket(stack.base_url) as socket:
        socket.authenticate(token=user.access_token)
        first_access, first_refresh = user.access_token, user.refresh_token

        rotated = expect(
            user.device.request(
                "POST", "/api/v1/auth/refresh", json={"refresh_token": first_refresh}
            ),
            200,
        )
        second_access, second_refresh = rotated["access_token"], rotated["refresh_token"]
        stack.secrets.extend([second_access, second_refresh])
        assert {second_access, second_refresh}.isdisjoint({first_access, first_refresh})
        expect(user.device.request("GET", "/api/v1/auth/me", token=first_access), 401)
        expect(user.device.request("GET", "/api/v1/auth/me", token=second_access), 200)

        # Two requests of one client racing: no sign-out, retry with the newest token.
        expect(
            user.device.request(
                "POST", "/api/v1/auth/refresh", json={"refresh_token": first_refresh}
            ),
            409,
            "refresh_token_rotated",
        )
        expect(user.device.request("GET", "/api/v1/auth/me", token=second_access), 200)

        third = expect(
            user.device.request(
                "POST", "/api/v1/auth/refresh", json={"refresh_token": second_refresh}
            ),
            200,
        )
        stack.secrets.extend([third["access_token"], third["refresh_token"]])

        # The first token is now two exchanges old: it was copied. The session ends.
        expect(
            user.device.request(
                "POST", "/api/v1/auth/refresh", json={"refresh_token": first_refresh}
            ),
            401,
            "refresh_token_reused",
        )
        revoked = socket.wait_for("session.revoked")
        assert revoked["data"]["reason"] == "refresh_token_reuse"
        assert socket.wait_closed() == (4401, "session_revoked")

    expect(user.device.request("GET", "/api/v1/auth/me", token=third["access_token"]), 401)


def test_events_socket_rejects_bad_authentication(stack: Stack) -> None:
    with EventSocket(stack.base_url) as socket:
        socket.send_json({"type": "hello"})
        assert socket.wait_closed() == (4400, "bad_auth_message")
    with EventSocket(stack.base_url) as socket:
        socket.send_json({"type": "auth", "token": "fha_" + "0" * 43})
        assert socket.wait_closed() == (4401, "invalid_token")


def _cookies(response_headers: list[str]) -> dict[str, tuple[str, str]]:
    """Cookie name -> (value, the full Set-Cookie line in lower case)."""
    cookies: dict[str, tuple[str, str]] = {}
    for line in response_headers:
        parsed: SimpleCookie = SimpleCookie()
        parsed.load(line)
        for name, morsel in parsed.items():
            cookies[name] = (morsel.value, line.lower())
    return cookies


def test_browser_session_uses_cookies_csrf_and_tickets(stack: Stack, owner: Account) -> None:
    user = create_account(stack, owner)
    # Cookie sign-in over plain HTTP is allowed only from the loopback address
    # in production, so this device does not claim another address.
    browser = Device(stack.base_url, forwarded=False)
    login = browser.request(
        "POST",
        "/api/v1/auth/login",
        json={
            "username": user.username,
            "password": user.password,
            **APP_DEVICE,
            "platform": "web",
            "use_cookies": True,
        },
    )
    body = expect(login, 200)
    assert body["access_token"] is None
    assert body["refresh_token"] is None
    csrf = body["csrf_token"]

    cookies = _cookies(login.headers.get_list("set-cookie"))
    access, access_line = cookies["framehall_access"]
    refresh, refresh_line = cookies["framehall_refresh"]
    assert cookies["framehall_csrf"][0] == csrf
    stack.secrets.extend([access, refresh, csrf])
    for line in (access_line, refresh_line):
        assert "httponly" in line
        assert "samesite=strict" in line
        assert "secure" in line  # always in production
    assert "path=/api/v1/auth" in refresh_line
    assert "httponly" not in cookies["framehall_csrf"][1]

    # The client's cookie jar would hold back Secure cookies over plain HTTP,
    # as browsers do except for localhost; send them as a browser on localhost does.
    cookie_header = {"Cookie": f"framehall_access={access}; framehall_csrf={csrf}"}
    browser.http.cookies.clear()
    expect(browser.request("GET", "/api/v1/auth/me", headers=cookie_header), 200)
    expect(
        browser.request("POST", "/api/v1/events/ticket", headers=cookie_header),
        403,
        "csrf_failed",
    )
    with_csrf = {**cookie_header, "X-CSRF-Token": csrf}
    ticket = expect(browser.request("POST", "/api/v1/events/ticket", headers=with_csrf), 200)
    stack.secrets.append(ticket["ticket"])
    assert ticket["ticket"].startswith("fhw_")

    with pytest.raises(InvalidStatus) as refused:
        EventSocket(stack.base_url, headers={"Origin": "https://attacker.example"})
    assert refused.value.response.status_code == 403

    with EventSocket(stack.base_url) as socket:
        socket.authenticate(ticket=ticket["ticket"])
        with EventSocket(stack.base_url) as reuse:
            reuse.send_json({"type": "auth", "ticket": ticket["ticket"]})
            assert reuse.wait_closed() == (4401, "invalid_ticket")

        expect(browser.request("POST", "/api/v1/auth/logout", headers=with_csrf), 204)
        assert socket.wait_for("session.revoked")["data"]["reason"] == "logout"
        assert socket.wait_closed() == (4401, "session_revoked")
