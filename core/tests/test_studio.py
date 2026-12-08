"""Core serves the built Studio from ``/`` (framehall.studio)."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from framehall.app import create_app
from framehall.studio import StudioError, load_studio
from tests.conftest import SettingsFactory, open_client

INDEX = b"<!doctype html><title>FRAMEHALL Studio</title><script src=/assets/app-1a2b.js></script>"
SCRIPT = b"console.log('studio')"
VIDEO = bytes(range(256)) * 4  # 1024 bytes
SECRET = b"outside the Studio"


@pytest.fixture
def studio_dir(tmp_path: Path) -> Path:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_bytes(SECRET)
    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    (dist / "index.html").write_bytes(INDEX)
    (dist / "favicon.ico").write_bytes(b"icon")
    (dist / "site.webmanifest").write_bytes(b'{"name": "FRAMEHALL"}')
    (dist / ".env").write_bytes(SECRET)
    (assets / "app-1a2b.js").write_bytes(SCRIPT)
    (assets / "intro-3c4d.mp4").write_bytes(VIDEO)
    os.symlink(outside / "secret.txt", dist / "leak.txt")
    os.symlink(outside / "secret.txt", assets / "leak-5e6f.js")
    os.symlink(outside, dist / "linked")
    return dist


@pytest.fixture
async def studio(
    make_settings: SettingsFactory, studio_dir: Path
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(make_settings(studio_dir=studio_dir))
    async for client in open_client(app):
        yield client


def _assert_studio_headers(response: httpx.Response) -> None:
    policy = response.headers["content-security-policy"]
    assert "default-src 'self'" in policy
    assert "script-src 'self';" in policy
    assert "unsafe-inline" not in policy
    assert "frame-ancestors 'none'" in policy
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "same-origin"
    assert response.headers["cross-origin-opener-policy"] == "same-origin"


async def test_the_start_page_is_index_html_revalidated_every_time(
    studio: httpx.AsyncClient,
) -> None:
    response = await studio.get("/")
    assert response.status_code == 200
    assert response.content == INDEX
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert response.headers["cache-control"] == "no-cache"
    _assert_studio_headers(response)


@pytest.mark.parametrize("path", ["/library", "/settings/users/3", "/profiles?next=%2F"])
async def test_the_studios_own_routes_answer_index_html(
    studio: httpx.AsyncClient, path: str
) -> None:
    response = await studio.get(path)
    assert response.status_code == 200
    assert response.content == INDEX
    assert response.headers["cache-control"] == "no-cache"


async def test_assets_are_cached_for_a_year(studio: httpx.AsyncClient) -> None:
    response = await studio.get("/assets/app-1a2b.js")
    assert response.status_code == 200
    assert response.content == SCRIPT
    assert response.headers["content-type"] == "text/javascript; charset=utf-8"
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"
    _assert_studio_headers(response)


async def test_other_files_are_revalidated_and_answer_304(studio: httpx.AsyncClient) -> None:
    response = await studio.get("/site.webmanifest")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/manifest+json"
    assert response.headers["cache-control"] == "no-cache"
    again = await studio.get(
        "/site.webmanifest", headers={"if-none-match": response.headers["etag"]}
    )
    assert again.status_code == 304
    assert again.content == b""


async def test_a_missing_asset_is_a_404_and_not_index_html(studio: httpx.AsyncClient) -> None:
    response = await studio.get("/assets/app-0000.js")
    assert response.status_code == 404
    assert response.content != INDEX
    assert response.headers["content-type"] == "application/problem+json"


async def test_videos_answer_byte_ranges(studio: httpx.AsyncClient) -> None:
    response = await studio.get("/assets/intro-3c4d.mp4", headers={"range": "bytes=100-199"})
    assert response.status_code == 206
    assert response.headers["content-range"] == "bytes 100-199/1024"
    assert response.headers["content-type"] == "video/mp4"
    assert response.headers["accept-ranges"] == "bytes"
    assert response.content == VIDEO[100:200]

    head = await studio.head("/assets/intro-3c4d.mp4")
    assert head.status_code == 200
    assert head.headers["content-length"] == "1024"
    assert head.content == b""


@pytest.mark.parametrize("path", ["/leak.txt", "/linked/secret.txt", "/.env"])
async def test_links_and_hidden_files_are_not_served(studio: httpx.AsyncClient, path: str) -> None:
    response = await studio.get(path)
    assert response.status_code == 200
    assert response.content == INDEX


async def test_a_linked_asset_is_not_served(studio: httpx.AsyncClient) -> None:
    response = await studio.get("/assets/leak-5e6f.js")
    assert response.status_code == 404
    assert SECRET not in response.content


@pytest.mark.parametrize(
    "path", ["/%2e%2e/outside/secret.txt", "/assets/%2e%2e/%2e%2e/outside/secret.txt"]
)
async def test_no_path_leaves_the_studio(studio: httpx.AsyncClient, path: str) -> None:
    response = await studio.get(path)
    assert SECRET not in response.content


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
@pytest.mark.parametrize("path", ["/api", "/api/v1/nothing-here", "/health/nothing-here"])
async def test_cores_own_paths_keep_their_json_404(
    studio: httpx.AsyncClient, method: str, path: str
) -> None:
    response = await studio.request(method, path)
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"


async def test_core_still_answers_its_own_routes(studio: httpx.AsyncClient) -> None:
    response = await studio.get("/health/live")
    assert response.json() == {"status": "ok"}
    assert "content-security-policy" not in response.headers


async def test_outside_production_the_api_documentation_is_not_shadowed(
    studio: httpx.AsyncClient,
) -> None:
    response = await studio.get("/api/docs")
    assert response.status_code == 200
    assert response.content != INDEX
    assert "content-security-policy" not in response.headers
    # No OAuth helper among the Studio's paths (F-01).
    assert (await studio.get("/docs/oauth2-redirect")).content == INDEX


@pytest.mark.parametrize(("api_docs", "served"), [(None, False), (False, False), (True, True)])
async def test_production_serves_the_api_documentation_only_when_asked(
    make_settings: SettingsFactory, studio_dir: Path, api_docs: bool | None, served: bool
) -> None:
    """Swagger UI comes from a public CDN; in the Studio's origin it would run with an
    administrator's session (WEB-02)."""
    settings = make_settings(environment="production", studio_dir=studio_dir, api_docs=api_docs)
    async for client in open_client(create_app(settings)):
        docs = await client.get("/api/docs")
        helper = await client.get("/docs/oauth2-redirect")
        document = await client.get("/api/v1/openapi.json")
    if served:
        assert docs.status_code == 200
        assert b"swagger-ui" in docs.content
    else:
        assert docs.status_code == 404
        assert docs.headers["content-type"] == "application/problem+json"
    assert helper.content == INDEX
    assert document.status_code == 200
    assert document.json()["info"]["title"] == "FRAMEHALL Core"


@pytest.mark.parametrize(
    ("environment", "expected"), [("development", True), ("test", True), ("production", False)]
)
def test_the_api_documentation_is_off_in_production_by_default(
    make_settings: SettingsFactory, environment: str, expected: bool
) -> None:
    assert make_settings(environment=environment).effective_api_docs is expected
    assert make_settings(environment=environment, api_docs=not expected).effective_api_docs is (
        not expected
    )


async def test_only_get_and_head_reach_the_studio(studio: httpx.AsyncClient) -> None:
    response = await studio.post("/library")
    assert response.status_code == 405


async def test_every_response_says_nosniff_and_no_framing(client: httpx.AsyncClient) -> None:
    for response in (await client.get("/health/live"), await client.get("/api/v1/nothing-here")):
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"


async def test_without_a_studio_core_serves_no_pages(client: httpx.AsyncClient) -> None:
    response = await client.get("/")
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"


def test_core_does_not_start_without_index_html(
    make_settings: SettingsFactory, studio_dir: Path
) -> None:
    (studio_dir / "index.html").unlink()
    with pytest.raises(StudioError, match=r"no index\.html"):
        create_app(make_settings(studio_dir=studio_dir))


def test_core_does_not_start_with_a_missing_studio(
    make_settings: SettingsFactory, tmp_path: Path
) -> None:
    with pytest.raises(StudioError, match="cannot be read"):
        create_app(make_settings(studio_dir=tmp_path / "missing"))


def test_a_linked_index_html_is_not_enough(studio_dir: Path) -> None:
    (studio_dir / "index.html").unlink()
    os.symlink(studio_dir / "favicon.ico", studio_dir / "index.html")
    with pytest.raises(StudioError, match=r"no index\.html"):
        load_studio(studio_dir)


def test_the_studio_directory_must_be_absolute(make_settings: SettingsFactory) -> None:
    with pytest.raises(ValidationError, match="studio_dir"):
        make_settings(studio_dir="studio/dist")


def test_only_regular_files_are_indexed(studio_dir: Path) -> None:
    assert sorted(load_studio(studio_dir).files) == [
        "assets/app-1a2b.js",
        "assets/intro-3c4d.mp4",
        "favicon.ico",
        "index.html",
        "site.webmanifest",
    ]
