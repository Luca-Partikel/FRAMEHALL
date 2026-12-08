"""The test media catalogue (work package M1).

Short (2 s), small (320x180) files built from FFmpeg ``lavfi`` test sources
that cover the containers, codecs and track layouts FRAMEHALL has to handle.
All encodes use bit-exact flags and single-threaded encoders, so the same
FFmpeg build produces byte-identical files.

Expected properties of each file are asserted in ``tests/media/``.
"""

from __future__ import annotations

from tests.fixtures.media.generator import (
    BinaryInput,
    MediaFixture,
    PseudoRandomBytes,
    TextInput,
    Truncate,
    by_name,
)
from tests.fixtures.media.pgs import PgsCue, pgs_subtitles

DURATION = "2"
VIDEO_SIZE = "320x180"

BITEXACT = (
    "-fflags",
    "+bitexact",
    "-flags:v",
    "+bitexact",
    "-flags:a",
    "+bitexact",
    "-map_metadata:g",
    "-1",
)


def _video(rate: int = 25) -> tuple[str, ...]:
    return ("-f", "lavfi", "-i", f"testsrc2=size={VIDEO_SIZE}:rate={rate}:duration={DURATION}")


def _tone(frequency: int = 440, sample_rate: int = 48000) -> tuple[str, ...]:
    return (
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency={frequency}:sample_rate={sample_rate}:duration={DURATION}",
    )


def _x265(extra: str = "") -> tuple[str, ...]:
    params = "log-level=error:pools=none:frame-threads=1"
    return ("-c:v", "libx265", "-preset", "ultrafast", "-x265-params", f"{params}{extra}")


# Keyframe times of h264_irregular_gop_mkv in seconds (frames at 50 fps).
IRREGULAR_KEYFRAMES = (0, 3.2, 5.98, 7, 13, 25, 25.5, 27, 29)

SRT_ENGLISH = """1
00:00:00,000 --> 00:00:01,000
Hello from FRAMEHALL.

2
00:00:01,000 --> 00:00:02,000
Your Personal Cinema.
"""

WEBVTT_FRENCH = """WEBVTT

00:00:00.000 --> 00:00:01.000
Bonjour de FRAMEHALL.

00:00:01.000 --> 00:00:02.000
Deuxième réplique.
"""

ASS_GERMAN = """[Script Info]
ScriptType: v4.00+
PlayResX: 320
PlayResY: 180

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, \
Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, \
Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,16,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,1,\
0,2,10,10,10,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,Grüße von FRAMEHALL.
Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,Zweite Zeile.
"""

CHAPTERS = """;FFMETADATA1
[CHAPTER]
TIMEBASE=1/1000
START=0
END=1000
title=Opening
[CHAPTER]
TIMEBASE=1/1000
START=1000
END=2000
title=Ending
"""

HDR10_X265 = (
    ":hdr10=1:hdr10-opt=0:repeat-headers=1"
    ":colorprim=bt2020:transfer=smpte2084:colormatrix=bt2020nc"
    ":master-display=G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,1)"
    ":max-cll=1000,400"
)
HLG_X265 = ":colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc"

# Picture subtitles on a 320x180 canvas (see h264_pgs_mkv).
PGS_SUBTITLES = pgs_subtitles(
    (
        PgsCue(start=0.0, end=1.0, x=80, y=140, width=160, height=24, luma=235),
        PgsCue(start=1.0, end=2.0, x=40, y=10, width=64, height=20, luma=128),
    ),
    width=320,
    height=180,
)


CATALOG: tuple[MediaFixture, ...] = (
    MediaFixture(
        name="h264_aac_mp4",
        filename="h264_aac.mp4",
        description="H.264 High + AAC LC stereo in MP4 with faststart; the Direct Play baseline",
        tags=frozenset({"video"}),
        commands=(
            (
                *_video(25),
                *_tone(),
                "-map", "0:v", "-map", "1:a",
                "-c:v", "libx264", "-preset", "veryfast", "-profile:v", "high",
                "-pix_fmt", "yuv420p", "-threads", "1", "-g", "25",
                "-c:a", "aac", "-b:a", "128k", "-ac", "2",
                "-metadata:s:a:0", "language=eng",
                "-metadata", "title=FRAMEHALL H.264 sample",
                "-movflags", "+faststart",
                *BITEXACT, "{out}",
            ),
        ),
    ),
    MediaFixture(
        name="hevc_multi_mkv",
        filename="hevc_multi_audio_subs.mkv",
        description=(
            "HEVC Main in Matroska with AC-3 5.1 (eng, default) and AAC stereo (ger) audio, "
            "SRT (eng) and forced ASS (deu) subtitles and two chapters"
        ),
        tags=frozenset({"video"}),
        inputs=(
            TextInput("en.srt", SRT_ENGLISH),
            TextInput("de.ass", ASS_GERMAN),
            TextInput("chapters.txt", CHAPTERS),
        ),
        commands=(
            (
                *_video(24),
                *_tone(440),
                *_tone(660),
                "-i", "{work}/en.srt",
                "-i", "{work}/de.ass",
                "-f", "ffmetadata", "-i", "{work}/chapters.txt",
                "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:s", "-map", "4:s",
                "-map_chapters", "5",
                *_x265(), "-pix_fmt", "yuv420p",
                "-c:a:0", "ac3", "-b:a:0", "192k", "-ac:a:0", "6",
                "-c:a:1", "aac", "-b:a:1", "96k", "-ac:a:1", "2",
                "-c:s:0", "srt", "-c:s:1", "ass",
                "-metadata:s:a:0", "language=eng", "-metadata:s:a:0", "title=English 5.1",
                "-metadata:s:a:1", "language=ger", "-metadata:s:a:1", "title=Deutsch Stereo",
                "-metadata:s:s:0", "language=eng",
                "-metadata:s:s:1", "language=deu", "-metadata:s:s:1", "title=Deutsch (forced)",
                "-disposition:v:0", "default",
                "-disposition:a:0", "default", "-disposition:a:1", "0",
                "-disposition:s:0", "0", "-disposition:s:1", "forced",
                "-metadata", "title=FRAMEHALL HEVC sample",
                *BITEXACT, "{out}",
            ),
        ),
    ),
    MediaFixture(
        name="vp9_opus_webm",
        filename="vp9_opus.webm",
        description="VP9 + Opus stereo (fra) + WebVTT subtitles (fra) in WebM",
        tags=frozenset({"video"}),
        inputs=(TextInput("fr.vtt", WEBVTT_FRENCH),),
        commands=(
            (
                *_video(25),
                *_tone(),
                "-i", "{work}/fr.vtt",
                "-map", "0:v", "-map", "1:a", "-map", "2:s",
                "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8",
                "-row-mt", "0", "-threads", "1", "-b:v", "200k",
                "-c:a", "libopus", "-b:a", "64k", "-ac", "2",
                "-c:s", "webvtt",
                "-metadata:s:a:0", "language=fra", "-metadata:s:s:0", "language=fra",
                *BITEXACT, "{out}",
            ),
        ),
    ),
    MediaFixture(
        name="prores_pcm_mov",
        filename="prores_pcm.mov",
        description="ProRes 422 Proxy (10-bit 4:2:2) + 16-bit PCM in QuickTime MOV",
        tags=frozenset({"video"}),
        commands=(
            (
                *_video(25),
                *_tone(),
                "-map", "0:v", "-map", "1:a",
                "-c:v", "prores_ks", "-profile:v", "0", "-pix_fmt", "yuv422p10le",
                "-c:a", "pcm_s16le", "-ac", "2",
                *BITEXACT, "{out}",
            ),
        ),
    ),
    MediaFixture(
        name="h264_mov_text_m4v",
        filename="h264_aac_subs.m4v",
        description="H.264 + AAC + mov_text subtitles (eng) in M4V",
        tags=frozenset({"video"}),
        inputs=(TextInput("en.srt", SRT_ENGLISH),),
        commands=(
            (
                *_video(25),
                *_tone(),
                "-i", "{work}/en.srt",
                "-map", "0:v", "-map", "1:a", "-map", "2:s",
                "-c:v", "libx264", "-preset", "veryfast", "-profile:v", "main",
                "-pix_fmt", "yuv420p", "-threads", "1",
                "-c:a", "aac", "-b:a", "96k", "-ac", "2",
                "-c:s", "mov_text",
                "-metadata:s:a:0", "language=eng", "-metadata:s:s:0", "language=eng",
                *BITEXACT, "{out}",
            ),
        ),
    ),
    MediaFixture(
        name="mpeg2_interlaced_ts",
        filename="mpeg2_interlaced.ts",
        description="Interlaced MPEG-2 video (top field first) + MP2 audio (ger) in MPEG-TS",
        tags=frozenset({"video"}),
        commands=(
            (
                *_video(25),
                *_tone(),
                "-map", "0:v", "-map", "1:a",
                "-c:v", "mpeg2video", "-b:v", "1M", "-flags:v", "+ilme+ildct", "-top", "1",
                "-c:a", "mp2", "-b:a", "128k", "-ac", "2",
                "-metadata:s:a:0", "language=ger",
                *BITEXACT, "{out}",
            ),
        ),
    ),
    MediaFixture(
        name="mpeg4_mp3_avi",
        filename="mpeg4_mp3.avi",
        description="MPEG-4 Part 2 (XVID tag) + MP3 in AVI",
        tags=frozenset({"video"}),
        commands=(
            (
                *_video(25),
                *_tone(),
                "-map", "0:v", "-map", "1:a",
                "-c:v", "mpeg4", "-vtag", "XVID", "-q:v", "5",
                "-c:a", "libmp3lame", "-b:a", "128k", "-ac", "2",
                *BITEXACT, "{out}",
            ),
        ),
    ),
    MediaFixture(
        name="hdr10_hevc_mkv",
        filename="hdr10_hevc.mkv",
        description=(
            "HDR10: HEVC Main 10, BT.2020 / PQ with mastering display and content light "
            "level SEI, E-AC-3 5.1 (eng), in Matroska"
        ),
        tags=frozenset({"video", "hdr"}),
        commands=(
            (
                *_video(24),
                *_tone(),
                "-map", "0:v", "-map", "1:a",
                *_x265(HDR10_X265), "-pix_fmt", "yuv420p10le",
                "-color_primaries", "bt2020", "-color_trc", "smpte2084",
                "-colorspace", "bt2020nc",
                "-c:a", "eac3", "-b:a", "192k", "-ac", "6",
                "-metadata:s:a:0", "language=eng",
                *BITEXACT, "{out}",
            ),
        ),
    ),
    MediaFixture(
        name="hlg_hevc_mkv",
        filename="hlg_hevc.mkv",
        description="HLG: HEVC Main 10, BT.2020 / ARIB STD-B67, 50 fps, video only, Matroska",
        tags=frozenset({"video", "hdr"}),
        commands=(
            (
                *_video(50),
                *_x265(HLG_X265), "-pix_fmt", "yuv420p10le",
                "-color_primaries", "bt2020", "-color_trc", "arib-std-b67",
                "-colorspace", "bt2020nc",
                *BITEXACT, "{out}",
            ),
        ),
    ),
    MediaFixture(
        name="h264_pgs_mkv",
        filename="h264_pgs.mkv",
        description=(
            "H.264 in Matroska with Blu-ray PGS picture subtitles (eng): a white box"
            " at the bottom for the first second, a grey box at the top for the second"
        ),
        tags=frozenset({"video"}),
        inputs=(BinaryInput(name="subtitles.sup", data=PGS_SUBTITLES),),
        commands=(
            (
                *_video(25),
                "-i", "{work}/subtitles.sup",
                "-map", "0:v", "-map", "1:s",
                "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                "-threads", "1", "-g", "25",
                "-c:s", "copy", "-metadata:s:s:0", "language=eng",
                *BITEXACT, "{out}",
            ),
        ),
    ),
    MediaFixture(
        name="h264_rotated_mp4",
        filename="h264_rotated.mp4",
        description=(
            "H.264 in MP4 recorded sideways like a phone held upright: 320x180 coded,"
            " displayed rotated by 90 degrees clockwise"
        ),
        tags=frozenset({"video"}),
        commands=(
            (
                *_video(25),
                "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                "-threads", "1", "-g", "25",
                *BITEXACT, "{work}/upright.mp4",
            ),
            (
                # FFmpeg counts this rotation counter-clockwise.
                "-display_rotation", "270", "-i", "{work}/upright.mp4",
                "-c", "copy", *BITEXACT, "{out}",
            ),
        ),
    ),
    MediaFixture(
        name="h264_bframes_gop_mp4",
        filename="h264_bframes_irregular_gop.mp4",
        description=(
            "H.264 with B-frames at 50 fps and AAC in MP4, 32 seconds, with the keyframes"
            " of h264_irregular_gop_mkv; sample-exact timestamps (not milliseconds) for"
            " checking that restarted HLS runs write identical fragments"
        ),
        tags=frozenset({"video", "keyframes"}),
        commands=(
            (
                "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=50:duration=32",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=32",
                "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                "-threads", "1", "-crf", "45", "-bf", "3",
                "-x264-params", "keyint=1000:min-keyint=1000:scenecut=0",
                "-force_key_frames", ",".join(str(time) for time in IRREGULAR_KEYFRAMES),
                "-c:a", "aac", "-b:a", "64k",
                "-movflags", "+faststart",
                *BITEXACT, "{out}",
            ),
        ),
    ),
    MediaFixture(
        name="h264_irregular_gop_mkv",
        filename="h264_irregular_gop.mkv",
        description=(
            "H.264 at 50 fps with AAC in Matroska, 32 seconds, keyframes at irregular"
            " times: one just before the 6-second boundary (cut only because the audio"
            " starts 21 ms earlier) and a 12-second GOP that spans two boundaries"
        ),
        tags=frozenset({"video", "keyframes"}),
        commands=(
            (
                "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=50:duration=32",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=32",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-threads", "1", "-crf", "45",
                "-x264-params", "keyint=1000:min-keyint=1000:scenecut=0",
                "-force_key_frames", ",".join(str(time) for time in IRREGULAR_KEYFRAMES),
                "-c:a", "aac", "-b:a", "64k",
                *BITEXACT, "{out}",
            ),
        ),
    ),
    MediaFixture(
        name="mp3_cover",
        filename="tone_cover.mp3",
        description="MP3 stereo with ID3v2 tags and an attached JPEG cover",
        tags=frozenset({"audio"}),
        commands=(
            (
                "-f", "lavfi", "-i", "color=c=0x1f2a44:size=64x64:rate=1",
                "-frames:v", "1", "-c:v", "mjpeg", *BITEXACT, "{work}/cover.jpg",
            ),
            (
                *_tone(440, 44100),
                "-i", "{work}/cover.jpg",
                "-map", "0:a", "-map", "1:v",
                "-c:a", "libmp3lame", "-b:a", "128k", "-ac", "2",
                "-c:v", "copy", "-disposition:v", "attached_pic",
                "-id3v2_version", "3",
                "-metadata", "title=FRAMEHALL Tone", "-metadata", "artist=FRAMEHALL",
                "-metadata", "album=Test Media",
                "-metadata:s:v", "comment=Cover (front)",
                *BITEXACT, "{out}",
            ),
        ),
    ),
    MediaFixture(
        name="flac",
        filename="tone.flac",
        description="FLAC 16-bit 44.1 kHz stereo",
        tags=frozenset({"audio"}),
        commands=(
            (*_tone(440, 44100), "-c:a", "flac", "-sample_fmt", "s16", "-ac", "2",
             *BITEXACT, "{out}"),
        ),
    ),
    MediaFixture(
        name="alac_m4a",
        filename="tone_alac.m4a",
        description="ALAC 16-bit 44.1 kHz stereo in M4A",
        tags=frozenset({"audio"}),
        commands=(
            (*_tone(440, 44100), "-c:a", "alac", "-sample_fmt", "s16p", "-ac", "2",
             *BITEXACT, "{out}"),
        ),
    ),
    MediaFixture(
        name="wav_pcm24",
        filename="tone.wav",
        description="WAV with 24-bit PCM, 48 kHz stereo",
        tags=frozenset({"audio"}),
        commands=((*_tone(), "-c:a", "pcm_s24le", "-ac", "2", *BITEXACT, "{out}"),),
    ),
    MediaFixture(
        name="aac_m4a",
        filename="tone_aac.m4a",
        description="AAC LC 48 kHz stereo in M4A",
        tags=frozenset({"audio"}),
        commands=((*_tone(), "-c:a", "aac", "-b:a", "128k", "-ac", "2", *BITEXACT, "{out}"),),
    ),
    MediaFixture(
        name="opus_ogg",
        filename="tone.opus",
        description="Opus stereo in Ogg",
        tags=frozenset({"audio"}),
        commands=(
            (*_tone(), "-c:a", "libopus", "-b:a", "96k", "-ac", "2", *BITEXACT, "{out}"),
        ),
    ),
    MediaFixture(
        name="srt",
        filename="subtitles.srt",
        description="SubRip subtitles",
        tags=frozenset({"subtitle"}),
        text=SRT_ENGLISH,
    ),
    MediaFixture(
        name="vtt",
        filename="subtitles.vtt",
        description="WebVTT subtitles with non-ASCII text",
        tags=frozenset({"subtitle"}),
        text=WEBVTT_FRENCH,
    ),
    MediaFixture(
        name="ass",
        filename="subtitles.ass",
        description="Advanced SubStation Alpha subtitles with non-ASCII text",
        tags=frozenset({"subtitle"}),
        text=ASS_GERMAN,
    ),
    MediaFixture(
        name="corrupt_truncated_mp4",
        filename="corrupt_truncated.mp4",
        description="MP4 with the index (moov) at the end, cut off before it",
        tags=frozenset({"corrupt"}),
        commands=(
            (
                *_video(25),
                *_tone(),
                "-map", "0:v", "-map", "1:a",
                "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                "-threads", "1", "-c:a", "aac", "-ac", "2",
                *BITEXACT, "{work}/complete.mp4",
            ),
        ),
        truncate=Truncate(source="complete.mp4", keep_bytes=40_000),
    ),
    MediaFixture(
        name="corrupt_garbage_mkv",
        filename="corrupt_garbage.mkv",
        description="An EBML (Matroska) signature followed by pseudo-random bytes",
        tags=frozenset({"corrupt"}),
        random_bytes=PseudoRandomBytes(size=65_536, seed="framehall", header=b"\x1a\x45\xdf\xa3"),
    ),
)  # fmt: skip

FIXTURES = by_name(CATALOG)


def names_with_tag(tag: str) -> tuple[str, ...]:
    return tuple(fixture.name for fixture in CATALOG if tag in fixture.tags)
