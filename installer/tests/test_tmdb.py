"""The TMDB key: checking, storing it at the installation and with ``tmdb-key``."""

from __future__ import annotations

import io
import os
import stat
from pathlib import Path

import pytest

from framehall_installer import cli
from framehall_installer.manage import cli as manage_cli
from framehall_installer.manage.installation import Installation
from framehall_installer.manage.metadata import tmdb_key_operation
from framehall_installer.manage.operation import run_operation
from framehall_installer.plan.executor import compose_argv
from framehall_installer.plan.plan import StepKind
from framehall_installer.plan.runner import EventKind, RunEvent
from framehall_installer.plan.tmdb import (
    TmdbKeyError,
    check_tmdb_key,
    has_tmdb_key,
    read_tmdb_key_file,
    tmdb_key_path,
    write_tmdb_key,
)
from framehall_installer.unattended import EXIT_BLOCKED, EXIT_OK
from tests.manage_support import FakeSteps, make_commands, make_installation

# Made up, in the two forms TMDB hands out.
TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJhdWQiOiJmcmFtZWhhbGwtdGVzdCJ9.c2lnbmF0dXJlLWZvci10ZXN0cw"  # noqa: S105 - made up
KEY = "0123456789abcdef0123456789abcdef"
SERVICES = tuple(compose_argv("config", "--services"))


# --- checking and storing --------------------------------------------------------------------


@pytest.mark.parametrize("text", [TOKEN, KEY, f"  {TOKEN}\n", f"{KEY}\r\n"])
def test_tokens_and_api_keys_are_accepted(text: str) -> None:
    assert check_tmdb_key(text) == text.strip()


@pytest.mark.parametrize(
    "text",
    [
        "",
        "secret-value-for-the-test",
        KEY.upper(),
        KEY[:-1],
        f"{KEY}0",
        "eyJshort.eyJshort.sig",
        f"{TOKEN}\nFRAMEHALL_IMAGE=evil",
        f"Bearer {TOKEN}",
    ],
)
def test_other_text_is_refused_without_repeating_it(text: str) -> None:
    with pytest.raises(TmdbKeyError) as raised:
        check_tmdb_key(text)
    message = str(raised.value)
    if text.strip():
        assert "eyJ" in message
        assert text.strip() not in message
    else:
        assert message == "it is empty"


def test_a_key_file_is_read_and_checked(tmp_path: Path) -> None:
    good = tmp_path / "key"
    good.write_text(f"{TOKEN}\n")
    assert read_tmdb_key_file(str(good)) == TOKEN
    large = tmp_path / "large"
    large.write_bytes(b"a" * 5000)
    with pytest.raises(TmdbKeyError, match="larger than 4096 bytes"):
        read_tmdb_key_file(str(large))
    binary = tmp_path / "binary"
    binary.write_bytes("schlüssel".encode())
    with pytest.raises(TmdbKeyError, match="characters a TMDB key does not have"):
        read_tmdb_key_file(str(binary))
    with pytest.raises(FileNotFoundError):
        read_tmdb_key_file(str(tmp_path / "missing"))


def _secrets(tmp_path: Path) -> Path:
    directory = tmp_path / "config/secrets"
    directory.mkdir(parents=True)
    return directory


def test_the_key_replaces_the_file_with_one_of_mode_0400(tmp_path: Path) -> None:
    secrets = _secrets(tmp_path)
    old = secrets / "tmdb_api_key"
    old.write_text("")
    old_inode = old.stat().st_ino
    assert not has_tmdb_key(str(tmp_path))

    path = write_tmdb_key(str(tmp_path), TOKEN, owner=os.getuid())

    assert path == tmdb_key_path(str(tmp_path)) == str(old)
    written = Path(path)
    assert written.read_text() == f"{TOKEN}\n"
    status = written.stat()
    assert stat.S_IMODE(status.st_mode) == stat.S_IRUSR
    assert status.st_uid == os.getuid()
    # Renamed over the old file: a running container keeps the old one.
    assert status.st_ino != old_inode
    assert sorted(entry.name for entry in secrets.iterdir()) == ["tmdb_api_key"]
    assert has_tmdb_key(str(tmp_path))

    write_tmdb_key(str(tmp_path), "", owner=os.getuid())
    assert written.read_bytes() == b""
    assert not has_tmdb_key(str(tmp_path))


def test_the_key_needs_the_secrets_directory(tmp_path: Path) -> None:
    with pytest.raises(TmdbKeyError, match="does not exist; install FRAMEHALL first"):
        write_tmdb_key(str(tmp_path), KEY, owner=os.getuid())
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "config").mkdir()
    (tmp_path / "config/secrets").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(TmdbKeyError, match="is not a directory"):
        write_tmdb_key(str(tmp_path), KEY, owner=os.getuid())
    assert list((tmp_path / "elsewhere").iterdir()) == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root may give files away")
def test_a_failed_write_leaves_no_partial_file(tmp_path: Path) -> None:
    secrets = _secrets(tmp_path)
    (secrets / "tmdb_api_key").write_text("")
    with pytest.raises(PermissionError):
        write_tmdb_key(str(tmp_path), KEY, owner=0)  # chown needs root
    assert sorted(entry.name for entry in secrets.iterdir()) == ["tmdb_api_key"]
    assert (secrets / "tmdb_api_key").read_text() == ""


# --- tmdb-key ----------------------------------------------------------------------------------


def _installation(tmp_path: Path, *, services: str = "core\nmetadata\nworker\n") -> Installation:
    commands = make_commands()
    commands.outputs[SERVICES] = services
    return make_installation(tmp_path, commands=commands, steps=FakeSteps())


def test_the_operation_stores_the_key_and_restarts_its_readers(tmp_path: Path) -> None:
    installation = _installation(tmp_path)
    events: list[RunEvent] = []
    operation = tmdb_key_operation(installation, TOKEN, owner=os.getuid())

    assert run_operation(operation, events.append, log_path=None)

    key_file = Path(tmdb_key_path(installation.data_root))
    assert key_file.read_text() == f"{TOKEN}\n"
    assert stat.S_IMODE(key_file.stat().st_mode) == stat.S_IRUSR
    commands = installation.commands
    up = [argv for argv, _, _ in commands.calls if "up" in argv]  # type: ignore[attr-defined]
    assert up == [
        tuple(
            compose_argv(
                "up",
                "--detach",
                "--wait",
                "--wait-timeout",
                "300",
                "--no-deps",
                "--force-recreate",
                "core",
                "metadata",
            )
        )
    ]
    assert installation.deploy.kinds() == [StepKind.CHECK_READY]  # type: ignore[attr-defined]
    assert events[-1].kind is EventKind.FINISHED
    assert all(TOKEN not in event.message for event in events)

    removal = tmdb_key_operation(installation, None, owner=os.getuid())
    assert removal.title == "Remove the TMDB key"
    assert run_operation(removal, events.append, log_path=None)
    assert key_file.read_bytes() == b""


@pytest.mark.parametrize(
    ("key", "hint"),
    [(TOKEN, "Core may refuse the key: see"), (None, "See")],
    ids=["store", "remove"],
)
def test_a_failed_restart_says_where_to_look(tmp_path: Path, key: str | None, hint: str) -> None:
    installation = _installation(tmp_path)
    up = tuple(compose_argv("up"))
    installation.commands.fail[up] = "compose up ended with exit code 1"  # type: ignore[attr-defined]
    events: list[RunEvent] = []

    operation = tmdb_key_operation(installation, key, owner=os.getuid())
    assert not run_operation(operation, events.append, log_path=None)

    failed = [event for event in events if event.kind is EventKind.FAILED]
    assert failed
    assert f"{hint} 'docker compose logs core metadata'" in failed[-1].message
    assert installation.deploy.kinds() == []  # type: ignore[attr-defined]
    assert all(TOKEN not in event.message for event in events)


@pytest.fixture
def chosen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """The key each tmdb-key run would store (None: removed); nothing runs."""
    installation = _installation(tmp_path)
    monkeypatch.setattr(manage_cli, "load_installation", lambda *_a, **_k: (installation, None))
    stored: list[str | None] = []

    def operation(_installation: Installation, key: str | None) -> object:
        stored.append(key)
        return tmdb_key_operation(_installation, key)

    monkeypatch.setattr(manage_cli, "tmdb_key_operation", operation)
    monkeypatch.setattr(manage_cli, "run_printed", lambda _operation, **_kw: EXIT_OK)
    return stored


def test_without_yes_the_command_shows_what_it_does_and_asks_for_no_key(
    chosen: list[str | None], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{TOKEN}\n"))
    assert cli.main(["tmdb-key"]) == EXIT_BLOCKED
    out = capsys.readouterr().out
    assert "1. Store the TMDB key" in out
    assert "2. Restart Core and the metadata worker" in out
    assert "Run again with --yes" in out
    assert TOKEN not in out


def test_the_key_comes_from_standard_input(
    chosen: list[str | None], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(f"{TOKEN}\n"))
    assert cli.main(["tmdb-key", "--yes"]) == EXIT_OK
    assert chosen[-1] == TOKEN


def test_at_a_terminal_the_key_is_asked_for_without_echo(
    chosen: list[str | None], monkeypatch: pytest.MonkeyPatch
) -> None:
    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    prompts: list[str] = []

    def ask(prompt: str) -> str:
        prompts.append(prompt)
        return f" {KEY} "

    monkeypatch.setattr("sys.stdin", Terminal())
    monkeypatch.setattr("getpass.getpass", ask)
    assert cli.main(["tmdb-key", "--yes"]) == EXIT_OK
    assert chosen[-1] == KEY
    assert prompts == [manage_cli.KEY_PROMPT]


def test_the_key_comes_from_a_file_or_is_removed(chosen: list[str | None], tmp_path: Path) -> None:
    key_file = tmp_path / "token"
    key_file.write_text(TOKEN)
    assert cli.main(["tmdb-key", "--yes", "--file", str(key_file)]) == EXIT_OK
    assert chosen[-1] == TOKEN
    assert cli.main(["tmdb-key", "--yes", "--remove"]) == EXIT_OK
    assert chosen[-1] is None


@pytest.mark.parametrize(
    ("argv", "stdin", "message"),
    [
        (["--yes"], "not-a-key\n", "the TMDB key: this is neither"),
        (["--yes"], "\n", "the TMDB key: it is empty"),
        (["--yes", "--file", "/nonexistent/token"], "", "in /nonexistent/token: No such file"),
        (["--yes", "--remove", "--file", "/x"], "", "--remove takes no --file"),
    ],
)
def test_refused_keys_store_nothing(
    chosen: list[str | None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    stdin: str,
    message: str,
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    assert cli.main(["tmdb-key", *argv]) == 1
    err = capsys.readouterr().err
    assert message in err
    assert "not-a-key" not in err
    assert chosen == [] or argv == ["--yes", "--remove", "--file", "/x"]


def test_an_installation_without_a_metadata_worker_is_told_to_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    installation = _installation(tmp_path, services="core\nworker\n")
    monkeypatch.setattr(manage_cli, "load_installation", lambda *_a, **_k: (installation, None))
    assert cli.main(["tmdb-key", "--yes", "--remove"]) == 1
    assert "no metadata worker yet: run 'update'" in capsys.readouterr().err
    assert not Path(tmdb_key_path(installation.data_root)).exists()
