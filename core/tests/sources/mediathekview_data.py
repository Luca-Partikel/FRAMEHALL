"""Film list fixtures in the format MServer writes (no real data, no network)."""

from __future__ import annotations

import json
import lzma
from collections.abc import Sequence

COLUMNS = [
    "Sender", "Thema", "Titel", "Datum", "Zeit", "Dauer", "Größe [MB]", "Beschreibung", "Url",
    "Website", "Url Untertitel", "Url RTMP", "Url Klein", "Url RTMP Klein", "Url HD",
    "Url RTMP HD", "DatumL", "Url History", "Geo", "neu",
]  # fmt: skip

# 2026-12-07 20:15 UTC and later.
T0 = 1796674500


def row(
    channel: str,
    topic: str,
    title: str,
    url: str,
    *,
    timestamp: int = T0,
    duration: str = "01:28:30",
    size: str = "1700",
    description: str = "Beschreibung",
    website: str = "",
    subtitle: str = "",
    low: str = "",
    hd: str = "",
    geo: str = "",
) -> list[str]:
    return [
        channel, topic, title, "07.12.2026", "21:15:00", duration, size, description, url,
        website, subtitle, "", low, "", hd, "", str(timestamp), "", geo, "false",
    ]  # fmt: skip


def filmlist_text(
    entries: Sequence[Sequence[object]],
    *,
    created_utc: str = "08.12.2026, 01:00",
    list_id: str = "abc123",
    extra: str = "",
) -> str:
    meta = ["08.12.2026, 02:00", created_utc, "3", "MSearch [Vers.: 3.1.2]", list_id]
    parts = ['{"Filmliste":', json.dumps(meta), ',"Filmliste":', json.dumps(COLUMNS)]
    for entry in entries:
        parts += [',"X":', json.dumps(list(entry), ensure_ascii=False)]
    parts.append(extra)
    parts.append("}")
    return "".join(parts)


def filmlist_xz(entries: Sequence[Sequence[object]], **options: str) -> bytes:
    return lzma.compress(filmlist_text(entries, **options).encode("utf-8"))


TATORT_URL = "https://media.example.org/tatort/folge1_1280x720.mp4"

SAMPLE = [
    row(
        "ARD",
        "Tatort",
        "Borowski und das Haus am Meer",
        TATORT_URL,
        website="https://www.ardmediathek.de/video/tatort/folge1",
        subtitle="https://media.example.org/tatort/folge1.xml",
        low="33|folge1_640x360.mp4",
        hd="33|folge1_1920x1080.mp4",
        geo="DE-AT-CH",
        description="Erste Zeile\nZweite Zeile",
    ),
    row(
        "",
        "",
        "Murot und das Murmeltier",
        "https://media.example.org/tatort/folge2.mp4",
        timestamp=T0 - 86_400,
        website="https://www.ardmediathek.de/video/tatort/folge2",
    ),
    row(
        "ZDF",
        "heute journal",
        "heute journal vom 7. Dezember",
        "https://media.example.org/zdf/hj.mp4",
        timestamp=T0 - 3_600,
        duration="00:30:00",
    ),
    row(
        "ORF",
        "Zeit im Bild",
        "ZIB 2",
        "https://media.example.org/orf/zib2.mp4",
        timestamp=T0 - 7_200,
        duration="00:25:00",
        geo="AT",
    ),
    row(
        "3Sat",
        "Kulturzeit",
        "Kulturzeit aus München",
        "https://media.example.org/3sat/kulturzeit.mp4",
        timestamp=T0 - 10_800,
        duration="00:40:00",
    ),
    row(
        "ARTE.FR",
        "Documentaires",
        "Le mystère des pyramides",
        "https://media.example.org/arte/pyramides.mp4",
        timestamp=T0 - 14_400,
        subtitle="https://media.example.org/arte/pyramides.vtt",
    ),
    row(
        "ARD",
        "Sportschau",
        "Vorschau: Länderspiel",
        "https://media.example.org/ard/vorschau.mp4",
        timestamp=T0 + 5 * 86_400,
    ),
    row(
        "WDR",
        "Livestream",
        "WDR Livestream",
        "https://media.example.org/wdr/master.m3u8",
        timestamp=T0 - 20_000,
    ),
]
