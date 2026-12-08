from __future__ import annotations

import io
import random
import struct
import time
import zlib
from dataclasses import dataclass, field

import pytest
from PIL import Image as Picture

from framehall.metadata import Image, ImageKind
from framehall.metadata.logos import (
    MAX_CHECKED,
    READS_ON_DARK,
    choose_logo,
    logo_lightness,
    logo_preview_url,
    ranked_logos,
)
from framehall.metadata.providers import FetchedImage, ProviderResponseError

TMDB = "https://image.tmdb.org/t/p/original"
PREVIEW = "https://image.tmdb.org/t/p/w92"


def png(picture: Picture.Image, **options: object) -> bytes:
    buffer = io.BytesIO()
    picture.save(buffer, "PNG", **options)
    return buffer.getvalue()


def type_logo(ink: tuple[int, int, int], size: tuple[int, int] = (92, 30)) -> bytes:
    """Coloured type on a transparent background, like provider logos."""
    picture = Picture.new("RGBA", size, (0, 0, 0, 0))
    for x in range(10, size[0] - 10):
        for y in range(8, size[1] - 8):
            picture.putpixel((x, y), (*ink, 255))
    return png(picture)


BLACK = type_logo((0, 0, 0))
WHITE = type_logo((255, 255, 255))


def expected_lightness(picture: Picture.Image) -> float:
    """The apps' test, computed with Pillow's own decoder."""
    lightness = coverage = 0.0
    pixels = picture.convert("RGBA").tobytes()
    for index in range(0, len(pixels), 4):
        red, green, blue, alpha = pixels[index : index + 4]
        if alpha <= 51:
            continue
        weight = alpha / 255
        lightness += (0.2126 * red + 0.7152 * green + 0.0722 * blue) / 255 * weight
        coverage += weight
    return lightness / coverage if coverage else 0.0


def noise(mode: str, seed: int, size: tuple[int, int] = (37, 23)) -> Picture.Image:
    data = random.Random(seed).randbytes(size[0] * size[1] * 4)  # noqa: S311 - test pixels
    picture = Picture.frombytes("RGBA", size, data)
    if mode == "P":
        return picture.convert("RGB").quantize(colors=16)
    return picture.convert(mode)


@pytest.mark.parametrize("mode", ["RGBA", "RGB", "L", "LA", "P", "1"])
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_lightness_matches_a_full_decoder(mode: str, seed: int) -> None:
    picture = noise(mode, seed)
    assert logo_lightness(png(picture)) == pytest.approx(expected_lightness(picture), abs=1e-9)


def test_palette_transparency_and_small_depths() -> None:
    picture = Picture.new("P", (40, 12), 0)
    picture.putpalette([0, 0, 0, 255, 255, 255, 200, 30, 30, 10, 10, 10])
    for x in range(40):
        picture.putpixel((x, 3), 1)
        picture.putpixel((x, 7), 2)
    for bits in (2, 4, 8):
        data = png(picture, transparency=0, bits=bits)
        assert logo_lightness(data) == pytest.approx(
            expected_lightness(Picture.open(io.BytesIO(data))), abs=1e-9
        )


def test_grey_and_rgb_colour_keys() -> None:
    grey = Picture.new("L", (20, 10), 0)
    grey.paste(255, (5, 2, 15, 8))
    assert logo_lightness(png(grey, transparency=0)) == pytest.approx(1.0)
    rgb = Picture.new("RGB", (20, 10), (0, 0, 0))
    rgb.paste((255, 255, 255), (5, 2, 15, 8))
    assert logo_lightness(png(rgb, transparency=(0, 0, 0))) == pytest.approx(1.0)


def test_type_colours() -> None:
    assert logo_lightness(BLACK) == 0.0
    assert logo_lightness(WHITE) == pytest.approx(1.0)
    gold = logo_lightness(type_logo((212, 175, 55)))
    assert gold is not None
    assert gold >= READS_ON_DARK
    navy = logo_lightness(type_logo((20, 30, 90)))
    assert navy is not None
    assert navy < READS_ON_DARK
    empty = png(Picture.new("RGBA", (10, 10), (255, 255, 255, 0)))
    assert logo_lightness(empty) == 0.0


def chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def raw_png(
    width: int,
    height: int,
    *,
    depth: int = 8,
    color: int = 6,
    interlace: int = 0,
    rows: bytes | None = None,
    extra: bytes = b"",
) -> bytes:
    header = struct.pack(">IIBBBBB", width, height, depth, color, 0, 0, interlace)
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color]
    if rows is None:
        rows = (b"\x00" + b"\xff" * ((width * channels * depth + 7) // 8)) * height
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + extra
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def paeth(left: int, up: int, corner: int) -> int:
    estimate = left + up - corner
    distances = (abs(estimate - left), abs(estimate - up), abs(estimate - corner))
    return (left, up, corner)[distances.index(min(distances))]


def filtered(rows: list[bytes], method: int, step: int = 4) -> bytes:
    """Rows encoded with one PNG filter method, as an encoder would."""
    out = bytearray()
    previous = bytes(len(rows[0]))
    for row in rows:
        line = bytearray([method])
        for i, value in enumerate(row):
            left = row[i - step] if i >= step else 0
            corner = previous[i - step] if i >= step else 0
            guess = (
                0,
                left,
                previous[i],
                (left + previous[i]) >> 1,
                paeth(left, previous[i], corner),
            )
            line.append((value - guess[method]) & 0xFF)
        out += line
        previous = row
    return bytes(out)


@pytest.mark.parametrize("method", [0, 1, 2, 3, 4])
def test_every_filter_method(method: int) -> None:
    picture = noise("RGBA", method, (19, 11))
    data = picture.tobytes()
    rows = [data[y * 19 * 4 : (y + 1) * 19 * 4] for y in range(11)]
    encoded = raw_png(19, 11, rows=filtered(rows, method))
    assert logo_lightness(encoded) == pytest.approx(expected_lightness(picture), abs=1e-9)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"GIF89a" + b"\x00" * 40,
        raw_png(4, 4)[:-5],  # truncated
        raw_png(4, 4).replace(b"IEND", b"IENX"),  # broken checksum
        raw_png(4, 4, depth=16),
        raw_png(4, 4, interlace=1),
        raw_png(4, 4, color=6, depth=4),
        raw_png(300, 300),  # more pixels than a preview has
        raw_png(4, 4, rows=(b"\x07" + b"\xff" * 16) * 4),  # unknown filter
        raw_png(4, 4, rows=(b"\x00" + b"\xff" * 16) * 5),  # more data than the size
        raw_png(4, 4, rows=(b"\x00" + b"\xff" * 16) * 3),  # less
        raw_png(220, 220, rows=b"\x00" * 10_000_000),  # a compression bomb
        b"\x89PNG\r\n\x1a\n" + chunk(b"IDAT", b"") + chunk(b"IEND", b""),  # no header
        raw_png(4, 4, color=3, depth=8, rows=(b"\x00" + b"\x00" * 4) * 4),  # no palette
    ],
)
def test_unreadable_images(data: bytes) -> None:
    assert logo_lightness(data) is None


def test_palette_indexes_past_the_palette_are_unreadable() -> None:
    palette = chunk(b"PLTE", bytes([0, 0, 0, 255, 255, 255]))
    inside = raw_png(4, 2, color=3, rows=(b"\x00" + b"\x01" * 4) * 2, extra=palette)
    assert logo_lightness(inside) == pytest.approx(1.0)
    outside = raw_png(4, 2, color=3, rows=(b"\x00" + b"\x01\x05\x01\x01") * 2, extra=palette)
    assert logo_lightness(outside) is None


def test_input_over_64_kib_is_not_read() -> None:
    padding = chunk(b"tEXt", b"Comment\x00" + b"x" * (64 * 1024))
    assert logo_lightness(WHITE) == pytest.approx(1.0)
    padded = WHITE[:-12] + padding + WHITE[-12:]  # before IEND
    assert logo_lightness(padded) is None


def test_decompression_stops_at_the_expected_size(monkeypatch: pytest.MonkeyPatch) -> None:
    limits: list[int] = []
    real = zlib.decompressobj

    class Recording:
        def __init__(self) -> None:
            self.inner = real()

        def decompress(self, data: bytes, max_length: int = 0) -> bytes:
            limits.append(max_length)
            return self.inner.decompress(data, max_length)

    monkeypatch.setattr(zlib, "decompressobj", Recording)
    bomb = raw_png(200, 200, rows=b"\x00" * 60_000_000)
    assert len(bomb) < 64 * 1024
    assert logo_lightness(bomb) is None
    expected = 200 * (200 * 4 + 1)
    assert limits == [expected + 1]


def test_reading_is_bounded() -> None:
    hostile = [
        raw_png(250, 200, rows=(b"\x04" + b"\x9b" * 1000) * 200),
        raw_png(50_000, 1, depth=8, color=6, rows=b"\x04" + b"\x01" * 200_000),
        b"\x89PNG\r\n\x1a\n" + chunk(b"tEXt", b"a" * 60_000) + b"\x00" * 100,
        b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x00tEXt\x00\x00\x00\x00" * 4000,
    ]
    for data in hostile:
        started = time.perf_counter()
        logo_lightness(data)
        assert time.perf_counter() - started < 1.0
    assert logo_lightness(b"\x89PNG\r\n\x1a\n" + b"\x00" * (64 * 1024)) is None


@pytest.mark.parametrize(
    ("url", "preview"),
    [
        (f"{TMDB}/abc.png", f"{PREVIEW}/abc.png"),
        ("https://image.tmdb.org/t/p/w500/abc.png", f"{PREVIEW}/abc.png"),
        (f"{TMDB}/abc.svg", None),
        (f"{TMDB}/a/b.png", None),
        (f"{TMDB}/a?b.png", None),
        ("https://image.tmdb.org/t/p/w5x0/abc.png", None),
        ("https://static.tvmaze.com/uploads/abc.png", None),
        ("https://image.tmdb.org/t/p/", None),
    ],
)
def test_preview_urls(url: str, preview: str | None) -> None:
    assert logo_preview_url(url) == preview


def logo(name: str, language: str | None, score: float | None) -> Image:
    return Image(kind=ImageKind.LOGO, url=f"{TMDB}/{name}.png", language=language, score=score)


def test_ranking_keeps_the_usual_first_choice() -> None:
    images = [
        Image(kind=ImageKind.POSTER, url=f"{TMDB}/poster.jpg", language="de", score=9),
        logo("ja", "ja", 9),
        logo("en-top", "en", 8),
        logo("plain", None, 2),
        logo("de-low", "de", 1),
        logo("de-top", "de", 3),
        logo("en-low", "en", 1),
    ]
    ranked = [str(image.url).rsplit("/", 1)[1] for image in ranked_logos(images, "de")]
    assert ranked == ["de-top.png", "de-low.png", "plain.png", "en-top.png", "en-low.png"]
    # Only foreign logos: the first is the provider's best, others in its
    # language or English follow; a script the viewer may not read never does.
    only_foreign = [logo("ja", "ja", 9), logo("fr", "fr", 5), logo("en", "en", 4)]
    ranked = [str(image.url).rsplit("/", 1)[1] for image in ranked_logos(only_foreign, "de")]
    assert ranked == ["ja.png", "en.png"]
    assert ranked_logos([], "de") == []


@dataclass
class Previews:
    images: dict[str, bytes | Exception] = field(default_factory=dict)
    fetched: list[str] = field(default_factory=list)

    async def get_image(self, url: str) -> FetchedImage:
        self.fetched.append(url)
        data = self.images.get(url, BLACK)
        if isinstance(data, Exception):
            raise data
        return FetchedImage(data, "image/png" if data.startswith(b"\x89PNG") else "image/jpeg")


async def test_a_light_logo_wins_over_a_better_voted_dark_one() -> None:
    previews = Previews({f"{PREVIEW}/white.png": WHITE})
    images = [logo("black", "en", 5.4), logo("white", "en", 5.3), logo("other", "en", 5.0)]
    chosen = await choose_logo(images, "de", previews)
    assert chosen is not None
    assert chosen.url == f"{TMDB}/white.png"
    assert previews.fetched == [f"{PREVIEW}/black.png", f"{PREVIEW}/white.png"]


async def test_the_first_logo_stays_when_none_reads_on_dark() -> None:
    previews = Previews()
    images = [logo(f"dark{i}", "en", 10 - i) for i in range(8)]
    chosen = await choose_logo(images, "de", previews)
    assert chosen is not None
    assert chosen.url == f"{TMDB}/dark0.png"
    assert len(previews.fetched) == MAX_CHECKED


async def test_previews_that_fail_count_as_dark() -> None:
    previews = Previews(
        {
            f"{PREVIEW}/broken.png": ProviderResponseError("tmdb", "not an image"),
            f"{PREVIEW}/jpeg.png": b"\xff\xd8\xff" + b"\x00" * 20,
            f"{PREVIEW}/white.png": WHITE,
        }
    )
    images = [logo("broken", "de", 9), logo("jpeg", "de", 8), logo("white", "de", 7)]
    chosen = await choose_logo(images, "de", previews)
    assert chosen is not None
    assert chosen.url == f"{TMDB}/white.png"


async def test_nothing_is_fetched_without_a_choice() -> None:
    previews = Previews()
    single = [logo("black", "en", 5)]
    assert await choose_logo(single, "de", previews) == single[0]
    two = [logo("black", "en", 5), logo("white", "en", 4)]
    assert await choose_logo(two, "de", None) == two[0]
    assert await choose_logo([], "de", previews) is None
    assert previews.fetched == []
