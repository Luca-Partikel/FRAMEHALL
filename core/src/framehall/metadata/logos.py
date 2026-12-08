"""Choosing a logo that reads on FRAMEHALL's dark screens.

A provider's best-voted logo is often black type made for light pages. The
apps then show the title as text instead (Apple: ``LogoCheck.readsOnDark``).
:func:`choose_logo` keeps the usual order (the wanted language, no text, then
other languages, best vote first) but takes the first logo that reads on
dark, judged from a small preview with the apps' test: the alpha-weighted
mean luma (Rec. 709 on the stored values) of the pixels more than 20 %
opaque must be at least 0.45.

Previews are read by the small PNG reader below, in plain Python: provider
images are untrusted, and no image library's decoder runs on them outside
the sandbox that profile pictures use (Security AV-1). Its work is bounded:
at most 64 KiB in, 50,000 pixels, 8-bit samples (1, 2 or 4 bits for grey and
palette images), no interlacing. Anything else counts as unreadable.
"""

from __future__ import annotations

import zlib
from collections.abc import Callable, Iterator, Sequence
from typing import Final, Protocol

import structlog

from framehall.metadata.models import Image, ImageKind
from framehall.metadata.providers.errors import MetadataProviderError
from framehall.metadata.providers.http import FetchedImage

log = structlog.get_logger(__name__)

READS_ON_DARK: Final = 0.45
"""Lightness from which a logo reads on the apps' dark scrim (0 dark to 1 light)."""
MAX_CHECKED: Final = 4
"""Previews fetched at most for one item."""
MAX_PREVIEW_BYTES: Final = 64 * 1024
MAX_PIXELS: Final = 50_000

_VISIBLE_ALPHA: Final = 51  # more than 20 % opaque, as in the apps
_TMDB_IMAGES: Final = "https://image.tmdb.org/t/p/"
_PREVIEW_SIZE: Final = "w92"
_FILE_CHARACTERS: Final = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
)
_PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
_CHANNELS: Final = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_SMALL_DEPTHS: Final = frozenset({1, 2, 4, 8})

type _PixelReader = Callable[[bytes, int], tuple[int, int, int, int]]


class PreviewSource(Protocol):
    async def get_image(self, url: str) -> FetchedImage: ...


async def choose_logo(
    images: Sequence[Image], language: str | None, source: PreviewSource | None
) -> Image | None:
    """The logo to store: the first of the ranked logos that reads on dark,
    else the first, as :meth:`Details.best_image` would choose.

    ``source`` fetches the previews (the provider's image client); without
    one, or with a single logo, nothing is fetched.
    """
    ranked = ranked_logos(images, language)
    if not ranked:
        return None
    if len(ranked) == 1 or source is None:
        return ranked[0]
    for image in ranked[:MAX_CHECKED]:
        if await _reads_on_dark(image, source):
            return image
    return ranked[0]


def ranked_logos(images: Sequence[Image], language: str | None) -> list[Image]:
    """Logos in the order :meth:`Details.best_image` prefers them, the same
    first one; after it only logos in the wanted language, without text, in
    English or in the first one's language, so a light logo in a script the
    viewer may not read never wins.
    """

    def group(image: Image) -> int:
        if language is not None and image.language == language:
            return 0
        return 1 if image.language is None else 2

    logos = sorted(
        (image for image in images if image.kind is ImageKind.LOGO),
        key=lambda image: (group(image), -(image.score or 0.0)),
    )
    if not logos:
        return []
    allowed = {language, None, "en", logos[0].language}
    return [logos[0], *(image for image in logos[1:] if image.language in allowed)]


def logo_preview_url(url: str) -> str | None:
    """A small version of a TMDB image (92 pixels wide); ``None`` for other hosts."""
    if not url.startswith(_TMDB_IMAGES):
        return None
    size, separator, name = url[len(_TMDB_IMAGES) :].partition("/")
    sized = size == "original" or (size[:1] == "w" and size[1:].isdigit() and size[1:].isascii())
    if not separator or not sized or not name or not set(name) <= _FILE_CHARACTERS:
        return None
    if not name.lower().endswith(".png"):
        return None
    return f"{_TMDB_IMAGES}{_PREVIEW_SIZE}/{name}"


def logo_lightness(png: bytes) -> float | None:
    """Alpha-weighted mean luma of a PNG's visible pixels, from 0 (dark) to 1
    (light); 0 for an image without visible pixels; ``None`` when the image
    cannot be read here."""
    if len(png) > MAX_PREVIEW_BYTES:
        return None
    lightness = 0.0
    coverage = 0.0
    try:
        for red, green, blue, alpha in _rgba(png):
            if alpha <= _VISIBLE_ALPHA:
                continue
            weight = alpha / 255
            lightness += (0.2126 * red + 0.7152 * green + 0.0722 * blue) / 255 * weight
            coverage += weight
    except _UnreadableError:
        return None
    return lightness / coverage if coverage else 0.0


async def _reads_on_dark(image: Image, source: PreviewSource) -> bool:
    url = logo_preview_url(image.url)
    if url is None:
        return False
    try:
        fetched = await source.get_image(url)
    except MetadataProviderError as error:
        log.info("logo_preview_not_read", error=error.code)
        return False
    if fetched.content_type != "image/png":
        return False
    lightness = logo_lightness(fetched.data)
    return lightness is not None and lightness >= READS_ON_DARK


# --- PNG reading ------------------------------------------------------------


class _UnreadableError(Exception):
    """The PNG is broken, too large or of a kind this reader leaves out."""


def _chunks(data: bytes) -> Iterator[tuple[bytes, bytes]]:
    if not data.startswith(_PNG_SIGNATURE):
        raise _UnreadableError
    position = len(_PNG_SIGNATURE)
    while position + 12 <= len(data):
        length = int.from_bytes(data[position : position + 4], "big")
        kind = data[position + 4 : position + 8]
        end = position + 8 + length
        if end + 4 > len(data):
            raise _UnreadableError
        body = data[position + 8 : end]
        if zlib.crc32(body, zlib.crc32(kind)) != int.from_bytes(data[end : end + 4], "big"):
            raise _UnreadableError
        yield kind, body
        if kind == b"IEND":
            return
        position = end + 4
    raise _UnreadableError


def _rgba(data: bytes) -> Iterator[tuple[int, int, int, int]]:
    chunks = _chunks(data)
    kind, header = next(chunks, (b"", b""))
    if kind != b"IHDR" or len(header) != 13:
        raise _UnreadableError
    width = int.from_bytes(header[0:4], "big")
    height = int.from_bytes(header[4:8], "big")
    depth, color, compression, filtering, interlace = header[8:13]
    if width == 0 or height == 0 or width * height > MAX_PIXELS:
        raise _UnreadableError
    if color not in _CHANNELS or (compression, filtering, interlace) != (0, 0, 0):
        raise _UnreadableError
    if depth != 8 and not (color in (0, 3) and depth in _SMALL_DEPTHS):
        raise _UnreadableError
    palette: list[tuple[int, int, int]] = []
    transparency = b""
    compressed = bytearray()
    for kind, body in chunks:
        if kind == b"PLTE":
            if len(body) % 3 or len(body) > 768:
                raise _UnreadableError
            palette = [(body[i], body[i + 1], body[i + 2]) for i in range(0, len(body), 3)]
        elif kind == b"tRNS":
            transparency = body
        elif kind == b"IDAT":
            compressed += body
    if color == 3 and not palette:
        raise _UnreadableError
    bits = _CHANNELS[color] * depth
    row_bytes = (width * bits + 7) // 8
    rows = _unfiltered(bytes(compressed), height, row_bytes, max(1, bits // 8))
    pixel = _pixel_reader(color, depth, palette, transparency)
    for row in rows:
        for x in range(width):
            yield pixel(row, x)


def _unfiltered(compressed: bytes, height: int, row_bytes: int, step: int) -> Iterator[bytes]:
    expected = height * (row_bytes + 1)
    try:
        raw = zlib.decompressobj().decompress(compressed, expected + 1)
    except zlib.error:
        raise _UnreadableError from None
    if len(raw) != expected:
        raise _UnreadableError
    previous = bytearray(row_bytes)
    for y in range(height):
        start = y * (row_bytes + 1)
        method = raw[start]
        line = bytearray(raw[start + 1 : start + 1 + row_bytes])
        if method == 1:
            for i in range(step, row_bytes):
                line[i] = (line[i] + line[i - step]) & 0xFF
        elif method == 2:
            for i in range(row_bytes):
                line[i] = (line[i] + previous[i]) & 0xFF
        elif method == 3:
            for i in range(row_bytes):
                left = line[i - step] if i >= step else 0
                line[i] = (line[i] + ((left + previous[i]) >> 1)) & 0xFF
        elif method == 4:
            for i in range(row_bytes):
                left = line[i - step] if i >= step else 0
                corner = previous[i - step] if i >= step else 0
                line[i] = (line[i] + _paeth(left, previous[i], corner)) & 0xFF
        elif method != 0:
            raise _UnreadableError
        yield bytes(line)
        previous = line


def _paeth(left: int, up: int, corner: int) -> int:
    estimate = left + up - corner
    to_left, to_up, to_corner = abs(estimate - left), abs(estimate - up), abs(estimate - corner)
    if to_left <= to_up and to_left <= to_corner:
        return left
    return up if to_up <= to_corner else corner


def _pixel_reader(
    color: int, depth: int, palette: list[tuple[int, int, int]], transparency: bytes
) -> _PixelReader:
    if color == 6:
        return lambda row, x: (row[4 * x], row[4 * x + 1], row[4 * x + 2], row[4 * x + 3])
    if color == 4:
        return lambda row, x: (row[2 * x], row[2 * x], row[2 * x], row[2 * x + 1])
    if color == 2:
        key = (
            tuple(int.from_bytes(transparency[i : i + 2], "big") for i in (0, 2, 4))
            if len(transparency) == 6
            else None
        )

        def rgb(row: bytes, x: int) -> tuple[int, int, int, int]:
            red, green, blue = row[3 * x], row[3 * x + 1], row[3 * x + 2]
            return red, green, blue, 0 if (red, green, blue) == key else 255

        return rgb
    top = (1 << depth) - 1
    if color == 0:
        grey_key = int.from_bytes(transparency[0:2], "big") if len(transparency) == 2 else None

        def grey(row: bytes, x: int) -> tuple[int, int, int, int]:
            value = _sample(row, x, depth)
            level = value * 255 // top
            return level, level, level, 0 if value == grey_key else 255

        return grey
    alphas = transparency[: len(palette)]

    def indexed(row: bytes, x: int) -> tuple[int, int, int, int]:
        index = _sample(row, x, depth)
        if index >= len(palette):
            raise _UnreadableError
        red, green, blue = palette[index]
        return red, green, blue, alphas[index] if index < len(alphas) else 255

    return indexed


def _sample(row: bytes, x: int, depth: int) -> int:
    if depth == 8:
        return row[x]
    bit = x * depth
    return (row[bit >> 3] >> (8 - depth - (bit & 7))) & ((1 << depth) - 1)
