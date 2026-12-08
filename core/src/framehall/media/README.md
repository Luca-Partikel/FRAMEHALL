# FRAMEHALL Media Engine

Package `framehall.media`: media analysis and playback decisions now;
streaming, HLS and transcoding follow ([ADR-0009](../../../../docs/adr/0009-media-engine.md),
work packages M1–M9 in [TASKS.md](../../../../docs/TASKS.md)).

| Work package | State | Maturity |
| --- | --- | --- |
| M1 test media generator | IN_REVIEW | tested |
| M2 FFprobe analysis | IN_REVIEW | tested (not yet wired into library import; that is M6) |
| M3 playback decision | IN_REVIEW | tested (no API endpoint yet; that comes with M6–M9) |

Other modules import only from `framehall.media`, never from submodules.

## Analysis

```python
from pathlib import Path
from framehall.media import MediaTools, analyze_file

tools = MediaTools.discover()  # absolute paths of ffprobe/ffmpeg, or MediaToolNotFoundError
analysis = await analyze_file(
    "/srv/framehall/media/Movies/Film (2026)/Film.mkv",
    allowed_roots=[Path("/srv/framehall/media")],
    tools=tools,
    time_limit=60,
)
analysis.container  # "matroska"
analysis.primary_video.hdr_format  # HdrFormat.HDR10
[a.language for a in analysis.audio_streams]  # ["eng", "deu"]
analysis.model_dump(mode="json")  # for storage and the API
```

`MediaAnalysis` (see `models.py`) holds: media kind (video, audio, subtitle),
normalised container (`mp4`, `m4v`, `m4a`, `mov`, `3gp`, `matroska`, `webm`,
otherwise FFmpeg's demuxer name such as `mpegts`, `avi`, `ogg`, `flac`), demuxer
names, ISO BMFF brand, duration, start time, size, overall bitrate, title,
format tags, chapters, and typed video, audio, subtitle, cover-art and other
streams. Per stream: index, codec, profile, four-character code, language
(ISO 639-2/T, see `languages.py`), title, bitrate, duration, dispositions.
Video adds resolution, aspect ratios, level, pixel format, bit depth, exact
frame rate, interlacing, colour properties, rotation and HDR: `sdr`, `hdr10`,
`hdr10_plus`, `hlg` or `dolby_vision`, with Dolby Vision configuration (and the
base layer's compatible format), mastering display and content light level.
Audio adds channels, layout, sample rate and bit depth (PCM and lossless only).
Subtitles say whether they are text based (convertible to WebVTT) or images.

Values FFprobe does not report are `None`; nothing is guessed. Problems that
do not stop the analysis (unknown codec, unknown duration, decoder errors
FFprobe printed) are listed in `warnings`. `analysis_version` changes when the
meaning of the result changes, so stored analyses can be refreshed.

HDR10 static metadata usually lives in the HEVC bitstream, not the container.
For video signalled as PQ, a second FFprobe call reads only the first frame to
get mastering display, content light level and HDR10+ metadata. If that call
fails, the analysis still succeeds with a warning.

## Playback decision

`decide_playback(analysis, client, request, settings)` is a pure function
(`decision.py`) that picks the cheapest way to deliver a file and says why
cheaper ways were ruled out:

| Mode | Delivery | What happens |
| --- | --- | --- |
| `direct_play` | `file` | The original file over HTTP range requests |
| `remux` | `hls` | Every selected stream copied into HLS fMP4 segments (ADR-0009: "Direct Stream (remux)") |
| `direct_stream` | `hls` | Video copied, audio re-encoded |
| `transcode` | `hls` | Video re-encoded (for audio-only files: the audio) |

Inputs (`capabilities.py`):

- `ClientCapabilities`, sent by the client: containers it plays as files;
  video codecs with profiles, level, size, bit depth, frame rate, dynamic
  ranges, interlacing and accepted MP4 sample entries (`hvc1`); audio codecs
  with channels and sample rate; separate subtitle formats (`webvtt`, `ass`)
  and subtitle codecs it renders from inside a file; HLS support; whether it
  can switch audio tracks; a bitrate limit. `BASELINE_CAPABILITIES` is the
  conservative profile for clients that send none.
- `PlaybackRequest`, the user's choice: audio stream or preferred languages
  (commentary tracks are skipped), subtitle stream, bitrate and quality limit
  (`max_height=720` means "fits a 1280x720 frame", so a 1920x800 film counts
  as 1080p), and whether direct play is allowed.
- `TranscodeSettings`, the server's side: video and audio encoders in order
  of preference (M5 hardware detection will fill these in) and whether this
  user may transcode at all.

Rules worth knowing:

- Dolby Vision plays directly on clients without it when the base layer is
  compatible (profile 8.1 and 7 as HDR10, 8.4 as HLG, 8.2 as SDR); profile 5
  and HDR on SDR clients are tone mapped to SDR. HDR10+ falls back to HDR10.
- A transcode keeps HDR only with an HEVC, VP9 or AV1 encoder and a client
  that shows that HDR format at 10 bits; otherwise the output is 8-bit SDR.
- Text subtitles are sent as separate WebVTT (or ASS) files and never force a
  transcode; image subtitles (PGS, VobSub, DVB) are shown embedded only during
  direct play on clients that render them, otherwise burned in.
- A wrong MP4 sample entry (`hev1` for Apple) or an audio track the client
  cannot switch to is fixed by a remux, not a transcode.
- Bitrate limits pick a resolution from a ladder (720p from about 2.4 Mbit/s
  for H.264; HEVC/VP9 need 60 %, AV1 50 %) and never exceed the source
  bitrate.

`PlaybackDecision` lists the stream plans (codec, size, bitrate, frame rate,
tone mapping, deinterlacing, subtitle delivery) for the command builder (M4)
and `reasons`, each with a stable `ReasonCode`, the stream it concerns and a
message. When nothing works (no HLS on the client, transcoding not allowed,
no encoder the client can decode, a subtitle file on its own),
`PlaybackNotPossibleError.reasons` explains why.

## Safety

- **Paths:** `resolve_media_file()` resolves every symbolic link and accepts
  only regular files inside one of the given library roots. Links that point
  out of a root, relative paths, directories, FIFOs and devices are rejected
  before any tool runs.
- **No shell:** tools run from argument lists with stdin closed, in their own
  session. Inputs are passed as `file:<absolute path>`, so names with a leading
  `-` or a `:` are never read as options or URLs.
- **Restricted input:** `-protocol_whitelist file` stops playlists and
  reference files from fetching URLs; `-format_whitelist` (see
  `DEMUXER_WHITELIST` in `tools.py`) accepts media containers, audio and
  subtitle formats only, and rejects HLS/DASH playlists, concat lists, image
  sequences, `lavfi` graphs and raw text.
- **Bounded:** every run has a time limit; stdout is capped (16 MiB) and stderr
  truncated (64 KiB). On timeout, error or cancellation of the caller, the tool
  is killed and reaped before the exception propagates.
- **Read-only:** analysis never writes to media files.
- Error details keep FFprobe's messages but reduce absolute paths to the file
  name. They are meant for logs and administrators.

## Errors

| Exception | `code` | Meaning |
| --- | --- | --- |
| `MediaPathError` | `media_path_invalid` | Not an allowed regular file inside a library root |
| `MediaFileNotFoundError` | `media_file_not_found` | The file does not exist |
| `MediaToolNotFoundError` | `media_tool_not_found` | FFprobe/FFmpeg missing or not executable |
| `MediaToolTimeoutError` | `media_tool_timeout` | Time limit reached; the tool was stopped |
| `MediaToolOutputError` | `media_tool_invalid_output` | Output too large or not the expected JSON |
| `MediaToolError` | `media_tool_error` | The tool could not be started for another reason |
| `MediaProbeError` | `media_unreadable` | Corrupt, truncated or not a media file |
| `UnsupportedMediaError` | `media_unsupported` | Format not accepted, or no playable stream |
| `PlaybackStreamNotFoundError` | `playback_stream_not_found` | The requested audio or subtitle stream does not exist |
| `PlaybackNotPossibleError` | `playback_not_possible` | No mode works; `reasons` says why |

All derive from `MediaError` and carry `message` and an optional `detail`.

## Test media

Tests never use committed media files. `tests/fixtures/media/catalog.py`
describes 20 short files built from FFmpeg `lavfi` sources: H.264/AAC MP4,
HEVC Matroska with two audio tracks, SRT and ASS subtitles and chapters,
VP9/Opus/WebVTT WebM, ProRes/PCM MOV, M4V with `mov_text`, interlaced MPEG-2
TS, MPEG-4/MP3 AVI, HDR10 and HLG HEVC, MP3 with cover art, FLAC, ALAC, WAV
(24-bit), AAC and Opus audio, SRT/WebVTT/ASS files, a truncated MP4 and a
damaged Matroska file. Encodes are bit-exact and single-threaded, so the same
FFmpeg build produces identical bytes (a test checks this).

Files are generated on first use and cached in `.pytest_cache` under a key
made from the recipe and the FFmpeg version. Generating all of them takes
about 3 seconds.

| Variable | Effect |
| --- | --- |
| `FRAMEHALL_TEST_MEDIA_DIR` | Cache directory instead of `.pytest_cache` |
| `FRAMEHALL_TEST_REQUIRE_MEDIA_TOOLS=1` | Fail instead of skip when FFmpeg/FFprobe are missing (CI) |

To look at the files, generate them into a directory (from `core/`):

```sh
uv run python -m tests.fixtures.media /tmp/framehall-media            # all
uv run python -m tests.fixtures.media /tmp/framehall-media hdr10_hevc_mkv srt
```

Run the media tests with `uv run pytest tests/media`. They need `ffmpeg` and
`ffprobe` on `PATH` (FFmpeg 6.1 with libx264, libx265, libvpx, libopus and
libmp3lame, as packaged by Debian and Ubuntu).

## Limitations

- HDR10+ detection reads the first frame only; titles that start without
  dynamic metadata are reported as HDR10. Dolby Vision and HDR10+ parsing is
  tested with recorded FFprobe output, because the test FFmpeg cannot encode
  either.
- WebM is told apart from Matroska by the `.webm` extension, because both use
  the same demuxer and FFprobe does not report the EBML document type.
- FFprobe's default probe size (5 MB) and analysis duration (5 s) are used;
  MPEG-TS recordings whose streams start late may need larger values later.
