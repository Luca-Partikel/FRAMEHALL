"""Rendering a profile picture from an upload (blocking, CPU-bound).

An upload is untrusted (threat model FILE-06). Only JPEG, PNG and WebP are
decoded, recognised by their first bytes and opened with that one decoder,
so no other image format's code ever runs. Sizes are checked from the
header before anything is decoded. What comes out is a new 512 x 512 JPEG
made from the pixels: no metadata of the upload (EXIF with location,
comments, ICC profiles) and no bytes of the original survive. Transparent
parts are filled with the dark background of the design system.

Core never calls ``render`` itself: it runs in the locked-down child
process ``framehall.profiles.render`` (Security AV-1). So this module
imports only the standard library and Pillow.
"""

from __future__ import annotations

import io
import warnings
from typing import Final

from PIL import Image, ImageOps, UnidentifiedImageError

AVATAR_SIZE: Final = 512
MAX_AVATAR_UPLOAD_BYTES: Final = 10 * 1024 * 1024
MAX_AVATAR_SIDE: Final = 10_000
# Pixels per format (Security AV-2). A PNG or WebP is decoded whole, about
# 9 bytes per pixel at the peak (16 MP: about 140 MiB); a JPEG decodes at a
# fraction of its size unless it is progressive (40 MP: about 240 MiB).
MAX_PIXELS: Final = {"JPEG": 40_000_000, "PNG": 16_000_000, "WEBP": 16_000_000}
MAX_AVATAR_PIXELS: Final = max(MAX_PIXELS.values())
JPEG_QUALITY: Final = 85
# Behind transparent pixels: the app background (design tokens, bg-base).
BACKGROUND: Final = (14, 12, 20)
# Large images are first shrunk by whole factors to at least this much on
# the short side, so turning and cutting work on a small copy.
_WORKING_SIDE: Final = AVATAR_SIZE * 2
_WORKING_MODES: Final = ("RGB", "RGBA")


class UnsupportedImageError(ValueError):
    """Not a JPEG, PNG or WebP image."""


class BrokenImageError(ValueError):
    """An image that cannot be read."""


class ImageTooLargeError(BrokenImageError):
    """More pixels than allowed for its format."""


def image_format(data: bytes) -> str | None:
    """``JPEG``, ``PNG`` or ``WEBP`` from the first bytes, else ``None``."""
    if data.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    return None


# Start-of-frame markers (SOF0-SOF15 without DHT, JPG and DAC).
_JPEG_FRAMES: Final = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
_JPEG_START_OF_SCAN: Final = 0xDA


def jpeg_size(data: bytes) -> tuple[int, int] | None:
    """Width and height from a JPEG's frame header, read without decoding.

    ``None`` unless ``data`` starts like a JPEG, ends with its end marker
    and has a frame header before the first scan (Security AV-7: Core
    checks what the child process sends before storing it).
    """
    if not (data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9")):
        return None
    position = 2
    while position + 4 <= len(data):
        if data[position] != 0xFF:
            return None
        marker = data[position + 1]
        if marker == 0xFF:  # fill byte
            position += 1
            continue
        length = int.from_bytes(data[position + 2 : position + 4], "big")
        if marker in _JPEG_FRAMES:
            if length < 8 or position + 9 > len(data):
                return None
            height = int.from_bytes(data[position + 5 : position + 7], "big")
            width = int.from_bytes(data[position + 7 : position + 9], "big")
            return width, height
        if marker == _JPEG_START_OF_SCAN or length < 2:
            return None
        position += 2 + length
    return None


def render(data: bytes) -> bytes:
    """The stored picture for an uploaded image.

    Raises ``UnsupportedImageError`` for anything but JPEG, PNG or WebP,
    ``ImageTooLargeError`` and ``BrokenImageError``.
    """
    kind = image_format(data)
    if kind is None:
        raise UnsupportedImageError
    with warnings.catch_warnings():
        # Pillow's own decompression bomb check warns first; refuse there too.
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        try:
            with Image.open(io.BytesIO(data), formats=(kind,)) as opened:
                width, height = opened.size
                if (
                    width * height > MAX_PIXELS[kind]
                    or max(width, height) > MAX_AVATAR_SIDE
                    or min(width, height) < 1
                ):
                    raise ImageTooLargeError
                square = _square(opened)
        except BrokenImageError:
            raise
        except (Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
            raise ImageTooLargeError from error
        except (
            UnidentifiedImageError,
            OSError,
            ValueError,
            SyntaxError,
            EOFError,
        ) as error:
            raise BrokenImageError from error
    flat = Image.new("RGB", square.size, BACKGROUND)
    flat.paste(square, mask=square.getchannel("A"))
    out = io.BytesIO()
    flat.save(out, "JPEG", quality=JPEG_QUALITY, optimize=True)
    return out.getvalue()


def _square(opened: Image.Image) -> Image.Image:
    # A JPEG can decode at a fraction of its size, which saves most of the work.
    opened.draft("RGB", (_WORKING_SIDE, _WORKING_SIDE))
    image = opened if opened.mode in _WORKING_MODES else opened.convert("RGBA")
    factor = min(image.size) // _WORKING_SIDE
    if factor >= 2:
        image = image.reduce(factor)
    # Turned as its EXIF orientation says (the metadata is copied along).
    image = ImageOps.exif_transpose(image)
    return ImageOps.fit(image, (AVATAR_SIZE, AVATAR_SIZE), Image.Resampling.LANCZOS).convert("RGBA")


def prepare() -> None:
    """Load every module ``render`` may need, by rendering small samples of
    each format, while files can still be read (before the lockdown)."""
    Image.init()
    for sample in _samples():
        render(sample)


def _samples() -> list[bytes]:
    exif = Image.Exif()
    exif[0x0112] = 6  # turned
    exif[0x010E] = "sample"
    samples = []
    for fmt, mode, options in (
        ("JPEG", "RGB", {"exif": exif.tobytes()}),
        ("JPEG", "RGB", {"progressive": True}),
        ("JPEG", "L", {}),
        ("JPEG", "CMYK", {}),
        ("PNG", "RGBA", {"exif": exif.tobytes()}),
        ("PNG", "P", {"transparency": 0}),
        ("PNG", "LA", {}),
        ("PNG", "I;16", {}),
        ("PNG", "1", {}),
        ("WEBP", "RGB", {"exif": exif.tobytes()}),
        ("WEBP", "RGBA", {"lossless": True}),
    ):
        out = io.BytesIO()
        Image.new(mode, (40, 30)).save(out, fmt, **options)
        samples.append(out.getvalue())
    out = io.BytesIO()
    frames = [Image.new("RGBA", (40, 30), (n * 60, 0, 0, 255)) for n in range(3)]
    frames[0].save(out, "WEBP", save_all=True, append_images=frames[1:], duration=40)
    samples.append(out.getvalue())
    return samples
