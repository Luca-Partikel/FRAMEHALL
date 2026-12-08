"""The TMDB key, which Core and the metadata worker read from a Compose secret.

``init-data-root.sh`` creates ``config/secrets/tmdb_api_key`` empty: no key,
so only TVmaze answers (shows). The installer writes a key the administrator
gives, during the installation or later with ``tmdb-key``. The key never
reaches a message, the log or the state file.
"""

from __future__ import annotations

import contextlib
import os
import re
import secrets
import stat

TMDB_KEY_FILE = "config/secrets/tmdb_api_key"
# Core and the metadata worker (core/Dockerfile).
CORE_UID = 10001
# What Core accepts (core/src/framehall/config.py): an API read access token,
# which TMDB shows first and Core sends as a bearer header, or a v3 API key.
_TMDB_KEY = re.compile(
    r"eyJ[A-Za-z0-9_-]{10,600}\.[A-Za-z0-9_-]{10,600}\.[A-Za-z0-9_-]{10,600}|[0-9a-f]{32}"
)


class TmdbKeyError(ValueError):
    """Not a key Core accepts, or the key file cannot be written. Never names the key."""


def check_tmdb_key(text: str) -> str:
    """The key without surrounding blanks; ``TmdbKeyError`` if Core would refuse it."""
    key = text.strip()
    if not key:
        raise TmdbKeyError("it is empty")
    if not _TMDB_KEY.fullmatch(key):
        msg = (
            "this is neither a TMDB API read access token (a long text that starts with "
            "eyJ) nor an API key (32 hexadecimal characters)"
        )
        raise TmdbKeyError(msg)
    return key


# A key file holds one line; anything longer is not a key.
MAX_KEY_FILE_BYTES = 4096


def read_tmdb_key_file(path: str) -> str:
    """The checked key from a file the administrator names; never shows it."""
    with open(path, "rb") as file:
        data = file.read(MAX_KEY_FILE_BYTES + 1)
    if len(data) > MAX_KEY_FILE_BYTES:
        raise TmdbKeyError(f"the file is larger than {MAX_KEY_FILE_BYTES} bytes")
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise TmdbKeyError("the file holds characters a TMDB key does not have") from None
    return check_tmdb_key(text)


def tmdb_key_path(data_root: str) -> str:
    return f"{data_root.rstrip('/')}/{TMDB_KEY_FILE}"


def has_tmdb_key(data_root: str) -> bool:
    """Whether the key file holds anything; never says what."""
    try:
        with open(tmdb_key_path(data_root), "rb") as file:
            return bool(file.read(4096).strip())
    except OSError:
        return False


def write_tmdb_key(data_root: str, key: str, *, owner: int = CORE_UID) -> str:
    """Replace the key file with ``key`` (empty: no key); returns its path.

    The new file belongs to ``owner`` with mode 0400 like the other secrets.
    It is written under a random name next to the old one and renamed over
    it, so a reader sees the old key or the new one, never a part. The
    secrets directory must already exist (``init-data-root.sh`` makes it).
    """
    path = tmdb_key_path(data_root)
    directory = os.path.dirname(path)
    try:
        status = os.lstat(directory)
    except FileNotFoundError:
        raise TmdbKeyError(f"{directory} does not exist; install FRAMEHALL first") from None
    if not stat.S_ISDIR(status.st_mode):
        raise TmdbKeyError(f"{directory} is not a directory")
    content = f"{key}\n".encode("ascii") if key else b""
    temporary = os.path.join(directory, f".tmdb_api_key.{secrets.token_hex(8)}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    descriptor = os.open(temporary, flags, stat.S_IRUSR)
    try:
        try:
            view = memoryview(content)
            while view:
                view = view[os.write(descriptor, view) :]
            os.fchown(descriptor, owner, owner)
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        os.replace(temporary, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary)
        raise
    directory_descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(directory_descriptor)
    finally:
        os.close(directory_descriptor)
    return path
