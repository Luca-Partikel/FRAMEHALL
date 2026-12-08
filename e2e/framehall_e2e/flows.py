"""Building blocks of the Phase 1 flows: first-run setup and accounts."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path

import httpx

from framehall_e2e.api import APP_DEVICE, Account, Device, expect, new_password, new_username
from framehall_e2e.stack import Stack

SETUP_TOKEN_FILE = "setup-token"  # noqa: S105 - a file name


@dataclass(frozen=True)
class SetupRecord:
    """What the first-run setup looked like, for the test that checks it."""

    required_before: bool
    token_file_mode: int | None
    wrong_token: httpx.Response
    created: httpx.Response
    replay: httpx.Response
    required_after: bool
    token_file_exists_after: bool | None


def read_setup_token(stack: Stack) -> tuple[str, int | None]:
    """The token as an operator gets it: from the file (managed) or the environment."""
    if stack.config_dir is not None:
        path = Path(stack.config_dir) / SETUP_TOKEN_FILE
        mode = stat.S_IMODE(os.stat(path).st_mode)
        return path.read_text(encoding="utf-8").strip(), mode
    assert stack.setup_token is not None  # noqa: S101 - guarded by the caller
    return stack.setup_token, None


def run_first_setup(stack: Stack) -> tuple[Account, SetupRecord]:
    """Create the first SUPERADMIN through ``/api/v1/setup`` and record every step."""
    device = Device(stack.base_url)
    required_before = expect(device.request("GET", "/api/v1/setup"), 200)["setup_required"]
    token, mode = read_setup_token(stack)
    stack.secrets.append(token)
    username = new_username("e2e-owner")
    password = new_password()
    stack.secrets.append(password)
    body = {"username": username, "password": password, **APP_DEVICE}

    wrong = device.request("POST", "/api/v1/setup", json={**body, "setup_token": "fhs_" + "0" * 43})
    created = device.request("POST", "/api/v1/setup", json={**body, "setup_token": token})
    replay = device.request("POST", "/api/v1/setup", json={**body, "setup_token": token})
    required_after = expect(device.request("GET", "/api/v1/setup"), 200)["setup_required"]
    exists_after = (
        (Path(stack.config_dir) / SETUP_TOKEN_FILE).exists() if stack.config_dir else None
    )
    expect(created, 201)
    owner = Account.from_login(device, password, created)
    stack.secrets.extend(owner.credentials)
    record = SetupRecord(
        required_before=required_before,
        token_file_mode=mode,
        wrong_token=wrong,
        created=created,
        replay=replay,
        required_after=required_after,
        token_file_exists_after=exists_after,
    )
    return owner, record


def create_account(stack: Stack, admin: Account, role: str = "user") -> Account:
    """An administrator creates an account; its owner signs in and replaces the temporary password.

    Returns the owner's signed-in session on a device of its own.
    """
    username = new_username()
    temporary = new_password()
    permanent = new_password()
    stack.secrets.extend([temporary, permanent])
    expect(
        admin.call(
            "POST",
            "/api/v1/users",
            json={"username": username, "password": temporary, "role": role},
        ),
        201,
    )
    device = Device(stack.base_url)
    signed_in = Account.from_login(device, temporary, expect_login(device, username, temporary))
    stack.secrets.extend(signed_in.credentials)
    expect(
        signed_in.call(
            "POST",
            "/api/v1/auth/password",
            json={"current_password": temporary, "new_password": permanent},
        ),
        204,
    )
    signed_in.password = permanent
    return signed_in


def expect_login(device: Device, username: str, password: str) -> httpx.Response:
    response = device.login(username, password)
    expect(response, 200)
    return response
