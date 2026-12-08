"""Browser sessions: HttpOnly cookies plus a CSRF header on state-changing requests."""

from __future__ import annotations

from http.cookies import SimpleCookie

import httpx
import pytest

from framehall.app import create_app
from tests.auth.conftest import UserFactory, login_body
from tests.conftest import SettingsFactory, open_client


def _set_cookies(response: httpx.Response) -> dict[str, SimpleCookie]:
    cookies: dict[str, SimpleCookie] = {}
    for header in response.headers.get_list("set-cookie"):
        cookie: SimpleCookie = SimpleCookie()
        cookie.load(header)
        for name in cookie:
            cookies[name] = cookie
    return cookies


def _cookie_header(response: httpx.Response) -> dict[str, str]:
    values = {name: jar[name].value for name, jar in _set_cookies(response).items()}
    return values


async def _cookie_login(client: httpx.AsyncClient) -> httpx.Response:
    client.cookies.clear()
    response = await client.post(
        "/api/v1/auth/login", json=login_body(platform="web", use_cookies=True)
    )
    assert response.status_code == 200, response.text
    return response


def _send(cookies: dict[str, str], *names: str) -> dict[str, str]:
    return {"Cookie": "; ".join(f"{name}={cookies[name]}" for name in names)}


async def test_cookie_login_keeps_tokens_out_of_the_body(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    response = await _cookie_login(client)
    body = response.json()
    assert body["access_token"] is None
    assert body["refresh_token"] is None

    cookies = _set_cookies(response)
    access = cookies["framehall_access"]["framehall_access"]
    refresh = cookies["framehall_refresh"]["framehall_refresh"]
    csrf = cookies["framehall_csrf"]["framehall_csrf"]
    assert access.value.startswith("fha_")
    assert access["httponly"] is True
    assert access["samesite"] == "strict"
    assert access["path"] == "/"
    assert refresh.value.startswith("fhr_")
    assert refresh["httponly"] is True
    assert refresh["path"] == "/api/v1/auth"
    assert csrf.value.startswith("fhc_")
    assert not csrf["httponly"]  # the page script reads it
    # Plain HTTP request with cookie_secure=auto: no Secure flag.
    assert not access["secure"]


async def test_secure_flag_can_be_forced(
    make_settings: SettingsFactory, create_user: UserFactory
) -> None:
    await create_user()
    app = create_app(make_settings(cookie_secure="always"))
    async for client in open_client(app):
        response = await _cookie_login(client)
    for jar in _set_cookies(response).values():
        for morsel in jar.values():
            assert morsel["secure"] is True


async def test_https_requests_get_secure_cookies(
    make_settings: SettingsFactory, create_user: UserFactory
) -> None:
    await create_user()
    app = create_app(make_settings())
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="https://framehall.test") as client,
    ):
        response = await _cookie_login(client)
    assert _set_cookies(response)["framehall_access"]["framehall_access"]["secure"] is True


async def test_reads_with_the_cookie_need_no_csrf_header(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    cookies = _cookie_header(await _cookie_login(client))
    client.cookies.clear()
    response = await client.get("/api/v1/auth/me", headers=_send(cookies, "framehall_access"))
    assert response.status_code == 200


@pytest.mark.parametrize("csrf", [None, "fhc_wrong"])
async def test_writes_with_the_cookie_need_the_csrf_header(
    client: httpx.AsyncClient, create_user: UserFactory, csrf: str | None
) -> None:
    await create_user()
    cookies = _cookie_header(await _cookie_login(client))
    client.cookies.clear()
    headers = _send(cookies, "framehall_access", "framehall_csrf")
    if csrf is not None:
        headers["X-CSRF-Token"] = csrf
    response = await client.post("/api/v1/auth/logout", headers=headers)
    assert response.status_code == 403
    assert response.json()["code"] == "csrf_failed"
    # Still signed in.
    me = await client.get("/api/v1/auth/me", headers=_send(cookies, "framehall_access"))
    assert me.status_code == 200


async def test_cookie_logout_with_csrf_clears_the_cookies(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    cookies = _cookie_header(await _cookie_login(client))
    client.cookies.clear()
    headers = _send(cookies, "framehall_access", "framehall_csrf")
    headers["X-CSRF-Token"] = cookies["framehall_csrf"]
    response = await client.post("/api/v1/auth/logout", headers=headers)
    assert response.status_code == 204
    cleared = _set_cookies(response)
    assert set(cleared) == {"framehall_access", "framehall_refresh", "framehall_csrf"}
    for name, jar in cleared.items():
        assert jar[name]["max-age"] == "0"
    me = await client.get("/api/v1/auth/me", headers=_send(cookies, "framehall_access"))
    assert me.status_code == 401


async def test_cookie_refresh_needs_csrf_and_rotates_all_cookies(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    cookies = _cookie_header(await _cookie_login(client))
    client.cookies.clear()

    without = await client.post(
        "/api/v1/auth/refresh", headers=_send(cookies, "framehall_refresh", "framehall_csrf")
    )
    assert without.status_code == 403
    assert without.json()["code"] == "csrf_failed"

    headers = _send(cookies, "framehall_refresh", "framehall_csrf")
    headers["X-CSRF-Token"] = cookies["framehall_csrf"]
    response = await client.post("/api/v1/auth/refresh", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["access_token"] is None
    renewed = _cookie_header(response)
    assert set(renewed) == {"framehall_access", "framehall_refresh", "framehall_csrf"}
    assert all(renewed[name] != cookies[name] for name in renewed)

    # The old CSRF token no longer authorises writes.
    stale = _send(renewed, "framehall_access")
    stale["X-CSRF-Token"] = cookies["framehall_csrf"]
    assert (await client.post("/api/v1/auth/logout", headers=stale)).status_code == 403
    fresh = _send(renewed, "framehall_access")
    fresh["X-CSRF-Token"] = renewed["framehall_csrf"]
    assert (await client.post("/api/v1/auth/logout", headers=fresh)).status_code == 204


async def test_bearer_requests_need_no_csrf_header(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    body = (await client.post("/api/v1/auth/login", json=login_body())).json()
    response = await client.post(
        "/api/v1/auth/logout", headers={"Authorization": f"Bearer {body['access_token']}"}
    )
    assert response.status_code == 204
    me = await client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"}
    )
    assert me.status_code == 401
