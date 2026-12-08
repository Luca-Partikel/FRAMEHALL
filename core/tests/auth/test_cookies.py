"""Browser sessions: HttpOnly cookies plus a CSRF header on state-changing requests."""

from __future__ import annotations

from http.cookies import SimpleCookie

import httpx
import pytest
from fastapi import FastAPI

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


def _client_at(
    app: FastAPI, address: str, base_url: str = "http://framehall.test"
) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(address, 50000))
    return httpx.AsyncClient(transport=transport, base_url=base_url)


async def test_csrf_token_is_also_in_the_body(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    response = await _cookie_login(client)
    assert response.json()["csrf_token"] == _cookie_header(response)["framehall_csrf"]
    bearer_body = (await client.post("/api/v1/auth/login", json=login_body())).json()
    assert bearer_body["csrf_token"] is None


async def test_production_refuses_cookie_login_over_plain_http(
    make_settings: SettingsFactory, create_user: UserFactory
) -> None:
    await create_user()
    app = create_app(make_settings(environment="production"))
    cookie_login = login_body(platform="web", use_cookies=True)
    async with app.router.lifespan_context(app):
        async with _client_at(app, "192.0.2.10") as lan:
            refused = await lan.post("/api/v1/auth/login", json=cookie_login)
            bearer_ok = await lan.post("/api/v1/auth/login", json=login_body())
        async with _client_at(app, "192.0.2.10", "https://framehall.test") as tls:
            https_ok = await tls.post("/api/v1/auth/login", json=cookie_login)
        async with _client_at(app, "127.0.0.1") as local:
            loopback_ok = await local.post("/api/v1/auth/login", json=cookie_login)
    assert refused.status_code == 400
    assert refused.json()["code"] == "https_required"
    assert bearer_ok.status_code == 200
    assert https_ok.status_code == 200
    assert loopback_ok.status_code == 200
    # Loopback HTTP still gets Secure cookies: browsers accept them from localhost.
    assert _set_cookies(loopback_ok)["framehall_access"]["framehall_access"]["secure"] is True


async def test_production_can_opt_in_to_plain_http_with_a_warning(
    make_settings: SettingsFactory,
    create_user: UserFactory,
    capsys: pytest.CaptureFixture[str],
) -> None:
    await create_user()
    app = create_app(make_settings(environment="production", cookie_secure="auto"))
    async with app.router.lifespan_context(app), _client_at(app, "192.0.2.10") as lan:
        response = await lan.post(
            "/api/v1/auth/login", json=login_body(platform="web", use_cookies=True)
        )
    assert response.status_code == 200
    assert not _set_cookies(response)["framehall_access"]["framehall_access"]["secure"]
    assert "plain_http_cookies_allowed" in capsys.readouterr().err


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Sec-Fetch-Site": "cross-site"},
    ],
)
async def test_cross_site_cookie_writes_are_rejected(
    client: httpx.AsyncClient, create_user: UserFactory, headers: dict[str, str]
) -> None:
    await create_user()
    cookies = _cookie_header(await _cookie_login(client))
    client.cookies.clear()
    request_headers = _send(cookies, "framehall_access", "framehall_csrf")
    request_headers["X-CSRF-Token"] = cookies["framehall_csrf"]
    request_headers.update(headers)
    response = await client.post("/api/v1/auth/logout", headers=request_headers)
    assert response.status_code == 403
    assert response.json()["code"] == "csrf_failed"
    assert response.json()["detail"] == "The request came from another site."


@pytest.mark.parametrize(
    "headers",
    [{"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"}],
)
async def test_cross_site_cookie_sign_in_is_rejected(
    client: httpx.AsyncClient, create_user: UserFactory, headers: dict[str, str]
) -> None:
    await create_user()
    client.cookies.clear()
    response = await client.post(
        "/api/v1/auth/login",
        json=login_body(platform="web", use_cookies=True),
        headers=headers,
    )
    assert response.status_code == 403
    assert response.json()["code"] == "csrf_failed"
    assert "set-cookie" not in response.headers


async def test_same_origin_cookie_writes_are_accepted(
    client: httpx.AsyncClient, create_user: UserFactory
) -> None:
    await create_user()
    cookies = _cookie_header(await _cookie_login(client))
    client.cookies.clear()
    headers = _send(cookies, "framehall_access", "framehall_csrf")
    headers.update(
        {
            "X-CSRF-Token": cookies["framehall_csrf"],
            "Origin": "http://framehall.test",
            "Sec-Fetch-Site": "same-origin",
        }
    )
    response = await client.post("/api/v1/auth/logout", headers=headers)
    assert response.status_code == 204
