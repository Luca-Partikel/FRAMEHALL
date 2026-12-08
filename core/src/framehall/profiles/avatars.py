"""Profile pictures: uploaded images, re-encoded before they are stored.

An upload is untrusted (threat model FILE-06): only JPEG, PNG and WebP are
decoded, recognised by their first bytes and opened with only those three
decoders, so no other image format's code ever runs. Images larger than
40 megapixels or 10,000 pixels on a side are refused before they are
decoded. What is stored is a new 512 x 512 JPEG made from the pixels: no
metadata of the upload (EXIF with location, comments, ICC profiles) and no
bytes of the original survive. Transparent parts are filled with the dark
background of the design system. Decoding runs in a thread, at most two at
a time per process.
"""

from __future__ import annotations

import asyncio
import io
import warnings
from typing import Final

from PIL import Image, ImageOps, UnidentifiedImageError

from framehall.api.errors import AppError
from framehall.auth.rate_limit import Limit
from framehall.library.artwork import StoreFolder
from framehall.metadata.providers import image_type

AVATAR_SIZE: Final = 512
MAX_AVATAR_UPLOAD_BYTES: Final = 10 * 1024 * 1024
MAX_AVATAR_PIXELS: Final = 40_000_000
MAX_AVATAR_SIDE: Final = 10_000
AVATAR_CONTENT_TYPE: Final = "image/jpeg"
JPEG_QUALITY: Final = 85
# Behind transparent pixels: the app background (design tokens, bg-base).
BACKGROUND: Final = (14, 12, 20)
_DECODERS: Final = ("JPEG", "PNG", "WEBP")
# Stored under <data>/metadata/avatars/ (framehall.library.artwork).
AVATARS: Final[StoreFolder] = "avatars"
AVATAR_UPLOADS_PER_ACCOUNT: Final = Limit("avatar-account", attempts=30, window_seconds=60 * 60)
CONCURRENT_DECODES: Final = 2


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


def render_avatar(data: bytes) -> bytes:
    """The stored picture for an uploaded image (blocking, CPU-bound).

    Raises ``AvatarTypeError`` for anything but JPEG, PNG or WebP and
    ``InvalidAvatarError`` for images that are too large or broken.
    """
    if image_type(data) is None:
        raise AvatarTypeError
    with warnings.catch_warnings():
        # Pillow's own decompression bomb check warns first; refuse there too.
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            with Image.open(io.BytesIO(data), formats=_DECODERS) as opened:
                width, height = opened.size
                if (
                    width * height > MAX_AVATAR_PIXELS
                    or max(width, height) > MAX_AVATAR_SIDE
                    or min(width, height) < 1
                ):
                    raise InvalidAvatarError("The image is too large.")
                # JPEG can decode at a fraction of the size, which saves most of the work.
                opened.draft("RGB", (AVATAR_SIZE * 2, AVATAR_SIZE * 2))
                image = ImageOps.exif_transpose(opened)
                square = ImageOps.fit(
                    image, (AVATAR_SIZE, AVATAR_SIZE), Image.Resampling.LANCZOS
                ).convert("RGBA")
        except (
            UnidentifiedImageError,
            Image.DecompressionBombError,
            Image.DecompressionBombWarning,
            OSError,
            ValueError,
            SyntaxError,
        ) as error:
            raise InvalidAvatarError from error
    flat = Image.new("RGB", square.size, BACKGROUND)
    flat.paste(square, mask=square.getchannel("A"))
    out = io.BytesIO()
    flat.save(out, "JPEG", quality=JPEG_QUALITY, optimize=True)
    return out.getvalue()


async def render_avatar_async(data: bytes, decodes: asyncio.Semaphore) -> bytes:
    """``render_avatar`` in a thread; ``decodes`` (one per app, see
    ``decode_slots``) bounds how many run at once."""
    async with decodes:
        return await asyncio.to_thread(render_avatar, data)


def decode_slots() -> asyncio.Semaphore:
    return asyncio.Semaphore(CONCURRENT_DECODES)
