"""Authorisation matrix: every Backend endpoint called by every role.

Each case says which status every kind of caller gets. Allowed calls are
real, successful requests, so a case fails both when a role gets in that
should not and when a role that should get in is turned away.

``test_every_backend_endpoint_is_covered`` keeps the matrix complete: an
endpoint under a Backend path prefix that is neither in ``MATRIX`` nor in
``PUBLIC`` fails the suite, so new endpoints get their row here.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine

from framehall.auth.passwords import hash_secret
from framehall.auth.permissions import (
    ROLE_PERMISSIONS,
    Permission,
    can_manage,
    has_permission,
)
from framehall.config import Settings
from framehall.db.ids import uuid7
from framehall.db.session import create_sessionmaker
from framehall.library import matching
from framehall.library.models import ItemKind, Library, LibraryKind, LibraryRoot, MediaItem
from framehall.profiles.models import Profile
from framehall.users.models import User, UserRole
from tests.accounts import PASSWORD, UserFactory, bearer, login
from tests.conftest import SettingsFactory
from tests.library.test_metadata import FakeProvider

ROLES = ("anonymous", "child", "user", "admin", "superadmin")
NEW_PASSWORD = "a brand new passphrase 42"

# Path prefixes of the Backend modules. Other workstreams test the
# authorisation of their own endpoints.
BACKEND_PREFIXES = (
    "/api/v1/auth",
    "/api/v1/setup",
    "/api/v1/system",
    "/api/v1/users",
    "/api/v1/profiles",
    "/api/v1/jobs",
    "/api/v1/events",
    "/api/v1/settings",
    "/api/v1/audit",
    "/api/v1/libraries",
    "/api/v1/items",
    "/api/v1/home",
    "/api/v1/playback",
    "/api/v1/watchlist",
    "/api/v1/people",
    "/api/v1/about",
    "/api/v1/search",
    "/api/v1/downloads",
)

# Endpoints that take no access token by design.
PUBLIC = {
    ("GET", "/api/v1/system/info"),
    ("GET", "/api/v1/setup"),
    ("POST", "/api/v1/setup"),
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/refresh"),
}


@dataclass(frozen=True)
class Case:
    method: str
    path: str
    # Expected status for anonymous, child, user, admin, superadmin callers.
    expected: tuple[int, int, int, int, int]
    body: dict[str, Any] | None = field(default=None)
    params: dict[str, Any] | None = field(default=None)

    @property
    def id(self) -> str:
        return f"{self.method} {self.path}"


ADMINS_ONLY_READ = (401, 403, 403, 200, 200)
ADMINS_ONLY_CREATE = (401, 403, 403, 201, 201)
SIGNED_IN = (401, 200, 200, 200, 200)
SIGNED_IN_NO_CONTENT = (401, 204, 204, 204, 204)
# Content lists need a profile on CHILD accounts (409 profile_required until one is selected).
CONTENT = (401, 409, 200, 200, 200)
# Watch progress belongs to a profile; the callers here have not selected one.
PROGRESS = (401, 409, 409, 409, 409)
# Another account's playback session (here: no playback session at all).
SIGNED_IN_NOT_FOUND = (401, 404, 404, 404, 404)
# Everyone but CHILD accounts manages their own profiles.
PROFILE_MANAGERS = (401, 403, 200, 200, 200)
PROFILE_MANAGERS_NO_CONTENT = (401, 403, 204, 204, 204)

MATRIX = (
    Case("GET", "/api/v1/users", ADMINS_ONLY_READ),
    Case(
        "POST",
        "/api/v1/users",
        ADMINS_ONLY_CREATE,
        body={"username": "newcomer", "password": PASSWORD},
    ),
    Case("GET", "/api/v1/users/{user_id}", ADMINS_ONLY_READ),
    Case("PATCH", "/api/v1/users/{user_id}", ADMINS_ONLY_READ, body={"disabled": True}),
    Case("DELETE", "/api/v1/users/{user_id}", (401, 403, 403, 204, 204)),
    Case("GET", "/api/v1/users/{user_id}/sessions", ADMINS_ONLY_READ),
    Case("DELETE", "/api/v1/users/{user_id}/sessions/{session_id}", (401, 403, 403, 204, 204)),
    Case("GET", "/api/v1/auth/me", SIGNED_IN),
    Case("GET", "/api/v1/auth/sessions", SIGNED_IN),
    Case("DELETE", "/api/v1/auth/sessions/{session_id}", SIGNED_IN_NO_CONTENT),
    Case("POST", "/api/v1/auth/logout", SIGNED_IN_NO_CONTENT),
    Case(
        "POST",
        "/api/v1/auth/reauthenticate",
        SIGNED_IN_NO_CONTENT,
        body={"password": PASSWORD},
    ),
    Case(
        "POST",
        "/api/v1/auth/password",
        SIGNED_IN_NO_CONTENT,
        body={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
    ),
    # {profile_id} is the caller's own second profile ("Extra").
    Case("GET", "/api/v1/profiles", SIGNED_IN),
    Case("POST", "/api/v1/profiles", (401, 403, 201, 201, 201), body={"display_name": "Guest"}),
    Case("PATCH", "/api/v1/profiles/{profile_id}", PROFILE_MANAGERS, body={"language": "de"}),
    Case("DELETE", "/api/v1/profiles/{profile_id}", PROFILE_MANAGERS_NO_CONTENT),
    Case(
        "PUT",
        "/api/v1/profiles/{profile_id}/pin",
        PROFILE_MANAGERS_NO_CONTENT,
        body={"pin": "2468"},
    ),
    Case("DELETE", "/api/v1/profiles/{profile_id}/pin", PROFILE_MANAGERS_NO_CONTENT),
    # No image in the body: managers pass the checks and get 415 for the missing picture.
    Case("PUT", "/api/v1/profiles/{profile_id}/avatar", (401, 403, 415, 415, 415)),
    Case("DELETE", "/api/v1/profiles/{profile_id}/avatar", PROFILE_MANAGERS_NO_CONTENT),
    # The profiles have no picture yet.
    Case("GET", "/api/v1/profiles/{profile_id}/avatar", SIGNED_IN_NOT_FOUND),
    Case("POST", "/api/v1/profiles/{profile_id}/select", SIGNED_IN, body={}),
    Case("GET", "/api/v1/users/{user_id}/profiles", ADMINS_ONLY_READ),
    Case("POST", "/api/v1/events/ticket", SIGNED_IN),
    Case(
        "POST",
        "/api/v1/users/{user_id}/profiles",
        ADMINS_ONLY_CREATE,
        body={"display_name": "Tom junior", "is_child": True, "max_age_rating": 12},
    ),
    # {library_id} is a library with one root; {media} is the server's media folder.
    Case("GET", "/api/v1/libraries", CONTENT),
    Case(
        "POST",
        "/api/v1/libraries",
        ADMINS_ONLY_CREATE,
        body={"name": "Filme", "kind": "movies", "roots": ["{media}/Filme"]},
    ),
    Case("GET", "/api/v1/libraries/folders", ADMINS_ONLY_READ),
    Case("GET", "/api/v1/libraries/{library_id}", CONTENT),
    Case("PATCH", "/api/v1/libraries/{library_id}", ADMINS_ONLY_READ, body={"language": "de"}),
    Case("DELETE", "/api/v1/libraries/{library_id}", (401, 403, 403, 204, 204)),
    Case("POST", "/api/v1/libraries/{library_id}/scan", (401, 403, 403, 202, 202)),
    Case(
        "POST",
        "/api/v1/libraries/{library_id}/remove-empty-roots",
        (401, 403, 403, 202, 202),
        body={"roots": ["{media}/Serien"]},
    ),
    # {item_id} is a movie rated for all ages in that library.
    Case("GET", "/api/v1/items", CONTENT),
    Case("GET", "/api/v1/items/{item_id}", CONTENT),
    Case("GET", "/api/v1/items/{item_id}/children", CONTENT),
    Case("PATCH", "/api/v1/items/{item_id}", ADMINS_ONLY_READ, body={"overview": "Neu"}),
    Case("PUT", "/api/v1/items/{item_id}/progress", PROGRESS, body={"position_seconds": 5}),
    Case("DELETE", "/api/v1/items/{item_id}/progress", PROGRESS),
    Case("POST", "/api/v1/items/{item_id}/watched", PROGRESS),
    Case("POST", "/api/v1/playback/sessions", PROGRESS, body={"item_id": "{item_id}"}),
    Case(
        "POST",
        "/api/v1/playback/sessions/{session_id}/progress",
        (401, 409, 404, 404, 404),  # CHILD accounts need a profile first
        body={"position_seconds": 1, "state": "playing"},
    ),
    Case("DELETE", "/api/v1/playback/sessions/{session_id}", SIGNED_IN_NOT_FOUND),
    Case("GET", "/api/v1/home", CONTENT),
    Case("GET", "/api/v1/watchlist", CONTENT),
    Case("PUT", "/api/v1/watchlist/{item_id}", PROGRESS),
    Case("DELETE", "/api/v1/watchlist/{item_id}", PROGRESS),
    # The item has no artwork yet; {person_id} names nobody.
    Case("GET", "/api/v1/items/{item_id}/artwork/{kind}", (401, 409, 404, 404, 404)),
    Case("GET", "/api/v1/people/{person_id}/image", (401, 409, 404, 404, 404)),
    Case("GET", "/api/v1/people/{person_id}", (401, 409, 404, 404, 404)),
    Case("GET", "/api/v1/search", CONTENT, params={"q": "matrix"}),
    Case("GET", "/api/v1/settings", ADMINS_ONLY_READ),
    Case("PATCH", "/api/v1/settings", ADMINS_ONLY_READ, body={"version": 1, "settings": {}}),
    Case("GET", "/api/v1/system/diagnostics", ADMINS_ONLY_READ),
    # The audit log is for SUPERADMIN accounts only.
    Case("GET", "/api/v1/audit", (401, 403, 403, 403, 200)),
    # {job_id} names no job.
    Case("GET", "/api/v1/jobs", ADMINS_ONLY_READ),
    Case("GET", "/api/v1/jobs/{job_id}", (401, 403, 403, 404, 404)),
    Case("POST", "/api/v1/jobs/{job_id}/cancel", (401, 403, 403, 404, 404)),
    # Downloads belong to a profile; {download_id} names none.
    Case("POST", "/api/v1/downloads", PROGRESS, body={"item_id": "{item_id}"}),
    Case("GET", "/api/v1/downloads", PROGRESS),
    Case("GET", "/api/v1/downloads/{download_id}", PROGRESS),
    Case("DELETE", "/api/v1/downloads/{download_id}", PROGRESS),
    Case("GET", "/api/v1/downloads/{download_id}/file", PROGRESS),
    Case("GET", "/api/v1/about/attributions", SIGNED_IN),
    Case("GET", "/api/v1/items/{item_id}/match-candidates", ADMINS_ONLY_READ),
    Case("GET", "/api/v1/items/{item_id}/match-search", ADMINS_ONLY_READ, params={"q": "Bambi"}),
    Case(
        "POST",
        "/api/v1/items/{item_id}/match",
        (401, 403, 403, 202, 202),
        body={"provider": "tmdb", "provider_id": "10020"},
    ),
    Case("POST", "/api/v1/items/{item_id}/metadata/refresh", (401, 403, 403, 202, 202)),
    Case("POST", "/api/v1/libraries/{library_id}/metadata/refresh", (401, 403, 403, 202, 202)),
)

CALLERS = {
    "child": ("kid", UserRole.CHILD),
    "user": ("anna", UserRole.USER),
    "admin": ("adam", UserRole.ADMIN),
    "superadmin": ("root", UserRole.SUPERADMIN),
}


@pytest.fixture
def media_dir(tmp_path: Path) -> Path:
    media = tmp_path / "media"
    for name in ("Filme", "Serien"):
        (media / name).mkdir(parents=True)
    return media


@pytest.fixture
def settings(make_settings: SettingsFactory, media_dir: Path) -> Settings:
    # TMDB counts as set up, so movies can be matched by hand; no job runs here.
    return make_settings(media_roots=[media_dir], tmdb_api_key="0" * 32)


@pytest.fixture(autouse=True)
def no_provider_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Searches at the metadata providers answer here, without a network."""

    @asynccontextmanager
    async def answering(settings: Settings) -> AsyncIterator[matching.Providers]:
        del settings
        yield matching.Providers([FakeProvider()], {})

    monkeypatch.setattr(matching, "open_providers", answering)


@pytest.fixture
async def library(db_engine: AsyncEngine, media_dir: Path) -> uuid.UUID:
    async with create_sessionmaker(db_engine)() as db:
        library = Library(id=uuid7(), name="Serien", kind=LibraryKind.SHOWS)
        db.add(library)
        await db.flush()
        db.add(LibraryRoot(library_id=library.id, path=str((media_dir / "Serien").resolve())))
        await db.commit()
        return library.id


@pytest.fixture
async def item(db_engine: AsyncEngine, library: uuid.UUID) -> uuid.UUID:
    async with create_sessionmaker(db_engine)() as db:
        movie = MediaItem(
            id=uuid7(),
            library_id=library,
            kind=ItemKind.MOVIE,
            match_key="movie:bambi:1942",
            title="Bambi",
            sort_title="bambi",
            age_rating=0,
        )
        db.add(movie)
        await db.commit()
        return movie.id


@cache
def _password_hash() -> str:
    return hash_secret(PASSWORD)


async def _make(create_user: UserFactory, username: str, role: UserRole) -> User:
    return await create_user(username, role=role, password_hash=_password_hash())


async def _extra_profile(db_engine: AsyncEngine, user: User) -> uuid.UUID:
    child = user.role == UserRole.CHILD
    async with create_sessionmaker(db_engine)() as db:
        profile = Profile(
            id=uuid7(),
            user_id=user.id,
            display_name="Extra",
            is_child=child,
            max_age_rating=0 if child else None,
        )
        db.add(profile)
        await db.commit()
        return profile.id


def _operations(app: FastAPI) -> set[tuple[str, str]]:
    paths: dict[str, dict[str, Any]] = app.openapi()["paths"]
    return {
        (method.upper(), path)
        for path, operations in paths.items()
        for method in operations
        if method in {"get", "post", "put", "patch", "delete"}
    }


def test_every_backend_endpoint_is_covered(app: FastAPI) -> None:
    backend = {op for op in _operations(app) if op[1].startswith(BACKEND_PREFIXES)}
    covered = {(case.method, case.path) for case in MATRIX} | PUBLIC
    missing = sorted(backend - covered)
    assert not missing, f"add these endpoints to MATRIX or PUBLIC in {__name__}: {missing}"
    stale = sorted(covered - backend)
    assert not stale, f"these matrix entries match no endpoint: {stale}"


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("case", MATRIX, ids=lambda case: case.id)
async def test_authorisation_matrix(
    client: httpx.AsyncClient,
    create_user: UserFactory,
    db_engine: AsyncEngine,
    library: uuid.UUID,
    item: uuid.UUID,
    media_dir: Path,
    case: Case,
    role: str,
) -> None:
    extra_profiles: dict[str, uuid.UUID] = {}
    for caller, (username, user_role) in CALLERS.items():
        account = await _make(create_user, username, user_role)
        extra_profiles[caller] = await _extra_profile(db_engine, account)
    target = await _make(create_user, "tom", UserRole.USER)
    target_session = (await login(client, "tom"))["session"]["id"]

    headers: dict[str, str] = {}
    own_session_id = str(uuid.uuid4())
    if role != "anonymous":
        username, _ = CALLERS[role]
        headers = bearer((await login(client, username))["access_token"])
        own_session_id = (await login(client, username, device_name="Second device"))["session"][
            "id"
        ]

    # {session_id}: the caller's own second session under /auth, the target's otherwise.
    session_id = own_session_id if case.path.startswith("/api/v1/auth") else target_session
    profile_id = extra_profiles.get(role, uuid.uuid4())
    path = case.path.format(
        user_id=target.id,
        session_id=session_id,
        profile_id=profile_id,
        library_id=library,
        item_id=item,
        kind="poster",
        person_id=uuid.uuid4(),
        download_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
    )
    body = case.body
    if body is not None and "roots" in body:
        body = {**body, "roots": [root.format(media=media_dir) for root in body["roots"]]}
    if body is not None and body.get("item_id") == "{item_id}":
        body = {**body, "item_id": str(item)}
    response = await client.request(
        case.method, path, json=body, params=case.params, headers=headers
    )

    expected = case.expected[ROLES.index(role)]
    assert response.status_code == expected, response.text
    if expected == 401:
        assert response.json()["code"] == "not_authenticated"
    if expected == 403:
        assert response.json()["code"] == "permission_denied"


@pytest.mark.parametrize(("method", "path"), sorted(PUBLIC))
async def test_public_endpoints_need_no_token(
    client: httpx.AsyncClient, create_user: UserFactory, method: str, path: str
) -> None:
    await _make(create_user, "anna", UserRole.USER)
    bodies: dict[tuple[str, str], dict[str, Any]] = {
        ("POST", "/api/v1/auth/login"): {
            "username": "anna",
            "password": PASSWORD,
            "device_name": "Phone",
            "platform": "ios",
        },
        ("POST", "/api/v1/auth/refresh"): {"refresh_token": "fhr_unknown"},
        ("POST", "/api/v1/setup"): {
            "setup_token": "fhs_unknown",
            "username": "owner",
            "password": NEW_PASSWORD,
            "device_name": "Laptop",
            "platform": "web",
        },
    }
    response = await client.request(method, path, json=bodies.get((method, path)))
    # The endpoint answers on its own terms, never with "sign in first".
    assert response.status_code < 500, response.text
    if response.status_code in {401, 403}:
        assert response.json()["code"] not in {"not_authenticated", "permission_denied"}


def test_role_permissions() -> None:
    assert ROLE_PERMISSIONS[UserRole.SUPERADMIN] == frozenset(Permission)
    assert ROLE_PERMISSIONS[UserRole.ADMIN] == {
        Permission.USERS_READ,
        Permission.USERS_MANAGE,
        Permission.SESSIONS_MANAGE,
        Permission.SETTINGS_MANAGE,
        Permission.JOBS_MANAGE,
        Permission.PROFILES_MANAGE,
        Permission.PROFILES_RESTRICT,
        Permission.LIBRARIES_MANAGE,
        Permission.SOURCES_MANAGE,
    }
    assert ROLE_PERMISSIONS[UserRole.USER] == {Permission.PROFILES_MANAGE}
    assert not any(has_permission(UserRole.CHILD, permission) for permission in Permission)


@pytest.mark.parametrize(
    ("actor", "manageable"),
    [
        (UserRole.SUPERADMIN, set(UserRole)),
        (UserRole.ADMIN, {UserRole.USER, UserRole.CHILD}),
        (UserRole.USER, set()),
        (UserRole.CHILD, set()),
    ],
)
def test_who_manages_whom(actor: UserRole, manageable: set[UserRole]) -> None:
    assert {target for target in UserRole if can_manage(actor, target)} == manageable
