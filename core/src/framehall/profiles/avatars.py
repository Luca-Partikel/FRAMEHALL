"""Profile pictures: uploaded images, re-encoded before they are stored.

An upload is untrusted (threat model FILE-06). It is rendered into a new
512 x 512 JPEG (``framehall.profiles.picture``) in a short-lived child
process that Core starts for each upload (``framehall.profiles.render``,
Security AV-1): without environment variables, with capped memory and CPU
time and, before it reads the upload, locked down by Landlock and seccomp
(``framehall.sandbox``), so a bug in an image decoder reaches none of
Core's secrets, files or connections. Core itself never decodes an upload,
and stores only what is a whole 512 x 512 JPEG by its frame header (AV-7).
At most two children run at a time per process; a slot is held until its
child has ended, also when the request is cancelled (AV-4). Where the
machine cannot lock the child down, uploads are refused (503).
"""

from __future__ import annotations

import contextlib
import subprocess
import sys
from typing import Final

import anyio
import structlog

from framehall.api.errors import AppError
from framehall.auth.rate_limit import Limit
from framehall.library.artwork import StoreFolder
from framehall.profiles import render
from framehall.profiles.picture import (
    AVATAR_SIZE,
    MAX_AVATAR_PIXELS,
    MAX_AVATAR_SIDE,
    MAX_AVATAR_UPLOAD_BYTES,
    MAX_PIXELS,
    image_format,
    jpeg_size,
)

log = structlog.get_logger(__name__)

__all__ = [
    "AVATARS",
    "AVATAR_CONTENT_TYPE",
    "AVATAR_SIZE",
    "AVATAR_UPLOADS_PER_ACCOUNT",
    "MAX_AVATAR_PIXELS",
    "MAX_AVATAR_SIDE",
    "MAX_AVATAR_UPLOAD_BYTES",
    "MAX_PIXELS",
    "AvatarNotFoundError",
    "AvatarProcessingUnavailableError",
    "AvatarTooLargeError",
    "AvatarTypeError",
    "InvalidAvatarError",
    "decode_slots",
    "render_avatar",
]

AVATAR_CONTENT_TYPE: Final = "image/jpeg"
# Stored under <data>/profiles/avatars/ (framehall.library.artwork).
AVATARS: Final[StoreFolder] = "avatars"
AVATAR_UPLOADS_PER_ACCOUNT: Final = Limit("avatar-account", attempts=30, window_seconds=60 * 60)
CONCURRENT_DECODES: Final = 2
# Wall clock for one child, start to end (it has 10 s of CPU time).
RENDER_TIMEOUT_SECONDS: Final = 20.0
# A 512 x 512 JPEG is far smaller; more output means a misbehaving child.
MAX_RENDERED_BYTES: Final = 2 * 1024 * 1024
_COMMAND: Final = (sys.executable, "-I", "-B", "-m", "framehall.profiles.render")


class AvatarTooLargeError(AppError):
    def __init__(self) -> None:
        super().__init__(
            413,
            "avatar_too_large",
            f"A profile picture may have at most {MAX_AVATAR_UPLOAD_BYTES // (1024 * 1024)} MiB.",
        )


class AvatarTypeError(AppError):
    def __init__(self) -> None:
        super().__init__(415, "avatar_type_unsupported", "Send a JPEG, PNG or WebP image.")


class AvatarNotFoundError(AppError):
    def __init__(self) -> None:
        super().__init__(404, "avatar_not_found", "The profile has no picture.")


class InvalidAvatarError(AppError):
    def __init__(self, detail: str = "The image cannot be read.") -> None:
        super().__init__(422, "invalid_avatar", detail)


class AvatarProcessingUnavailableError(AppError):
    def __init__(self) -> None:
        super().__init__(
            503,
            "avatar_processing_unavailable",
            "This server cannot read uploaded pictures safely: that needs a Linux kernel "
            "with Landlock on amd64 or arm64. Profile pictures cannot be set.",
        )


async def render_avatar(data: bytes, decodes: anyio.Semaphore) -> bytes:
    """The stored picture for an uploaded image, rendered in a locked-down
    child process; ``decodes`` (one per app, see ``decode_slots``) bounds
    how many run at once.

    Raises ``AvatarTypeError`` for anything but JPEG, PNG or WebP,
    ``InvalidAvatarError`` for images that are too large, broken or too slow
    to read, and ``AvatarProcessingUnavailableError`` without a sandbox.
    """
    if image_format(data) is None:
        raise AvatarTypeError
    async with decodes:
        returncode, rendered = await _run_child(data)
    if returncode == render.EXIT_OK and jpeg_size(rendered) == (AVATAR_SIZE, AVATAR_SIZE):
        return rendered
    if returncode == render.EXIT_UNSUPPORTED:
        raise AvatarTypeError
    if returncode == render.EXIT_TOO_LARGE:
        raise InvalidAvatarError("The image is too large.")
    if returncode == render.EXIT_NO_SANDBOX:
        log.error("avatar_sandbox_unavailable")
        raise AvatarProcessingUnavailableError
    if returncode != render.EXIT_BROKEN:
        # Killed (CPU or wall-clock limit, a crash) or an unexpected answer.
        log.warning("avatar_render_failed", returncode=returncode, output_bytes=len(rendered))
    raise InvalidAvatarError


async def _run_child(data: bytes) -> tuple[int | None, bytes]:
    """Run the renderer on ``data``: its exit status (``None`` when it was
    stopped for taking too long or answering too much) and its output.
    The child has ended when this returns, also on cancellation."""
    output = bytearray()
    try:
        with anyio.fail_after(RENDER_TIMEOUT_SECONDS):
            async with await anyio.open_process(
                _COMMAND,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env={},
                cwd="/",
            ) as process:
                stdin, stdout = process.stdin, process.stdout
                if stdin is None or stdout is None:  # pragma: no cover - opened with PIPE
                    raise AvatarProcessingUnavailableError
                with contextlib.suppress(anyio.BrokenResourceError, anyio.ClosedResourceError):
                    # A child that stopped reading says why in its exit status.
                    await stdin.send(data)
                await stdin.aclose()
                async for chunk in stdout:
                    output += chunk
                    if len(output) > MAX_RENDERED_BYTES:
                        process.kill()
                        await process.wait()
                        return None, bytes(output)
                return await process.wait(), bytes(output)
    except TimeoutError:
        return None, bytes(output)
    except OSError as error:
        log.error("avatar_renderer_not_started", error=str(error))
        raise AvatarProcessingUnavailableError from error


def decode_slots() -> anyio.Semaphore:
    return anyio.Semaphore(CONCURRENT_DECODES)
