# FRAMEHALL Media Engine

Package `framehall.media`: media analysis, playback decisions and the FFmpeg
commands for HLS streaming and subtitles; hardware acceleration, streaming
endpoints and transcode sessions follow ([ADR-0009](../../../../docs/adr/0009-media-engine.md),
work packages M1–M9 in [TASKS.md](../../../../docs/TASKS.md)).

| Work package | State | Maturity |
| --- | --- | --- |
| M1 test media generator | IN_REVIEW | tested |
| M2 FFprobe analysis | IN_REVIEW | tested (not yet wired into library import; that is M6) |
| M3 playback decision | IN_REVIEW | tested (no API endpoint yet; that comes with M6–M9) |
| M4 FFmpeg command builder | IN_REVIEW | tested with software encoders (sessions and endpoints are M7–M9) |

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

## Streaming commands

`build_hls_command(source, analysis, decision, output_dir, allowed_roots=...)`
(`commands.py`) turns a decision into one FFmpeg run that writes an HLS
playlist with fMP4 segments into `output_dir`: `index.m3u8`, `init.mp4` and
`segment_00000.m4s`, … (each segment first appears as `….m4s.tmp`; serve only
what the playlist lists). The result is an `FfmpegCommand` (argument list,
extra environment, playlist path and the displayed output size for the
master playlist).

```python
from framehall.media import HlsOptions, build_hls_command, decide_playback, run_ffmpeg

decision = decide_playback(analysis, client, request)
command = build_hls_command(
    path,
    analysis,
    decision,
    session_dir,  # exists, outside every library root
    allowed_roots=library_roots,
    tools=tools,
    hls=HlsOptions(segment_seconds=6, start_segment=0, progress=True),
)
await run_ffmpeg(command, time_limit=60)  # short jobs and tests only
```

| Plan | FFmpeg |
| --- | --- |
| Video copy | `-c:v copy`, sample entry from the plan (`hvc1`, `avc1`); Dolby Vision keeps its configuration box (`-strict unofficial`), profile 5 as `dvh1` |
| Video transcode | One filter chain: `bwdif` deinterlacing, `zscale` + `tonemap` (Hable) to BT.709 SDR, picture subtitles overlaid, `scale`, text subtitles rendered with libass, `fps`, then 8-bit or 10-bit 4:2:0 |
| Encoders | `libx264`, `libx265` (HDR10 with mastering display and light level, or HLG), `libsvtav1`, `libvpx-vp9`; target bitrate with an equal peak and a two-second buffer (SVT-AV1: target only); keyframes forced on every segment boundary, closed GOPs |
| Audio copy | `-c:a copy`; AAC from MPEG-TS loses its ADTS headers (`aac_adtstoasc`) |
| Audio transcode | `aac`, `libopus`, `libmp3lame`, `ac3`, `eac3`, `flac` with an explicit channel layout (Opus refuses FFmpeg's default 4.0 and the common 5.1(side) layouts), sample rate and bitrate |
| Muxing | `-f hls -hls_segment_type fmp4 -hls_playlist_type event -hls_flags independent_segments+temp_file`, no source tags or chapters |

Seeking: `HlsOptions.start_segment` starts FFmpeg at that segment's time
(`-ss` before the input) and keeps the film's time in the output
(`-start_number`, `-output_ts_offset`), so a player can join segments from
different runs. Text subtitles stay in sync after a seek. Rotated video
(phones) is turned upright when transcoded and keeps its rotation flag when
copied. `EncodingOptions` sets the speed preset (`speed`, `balanced`,
`quality`) and encoder threads. With `progress=True`, FFmpeg writes progress
blocks to stdout; `ProgressParser` turns them into `FfmpegProgress`
(position, frames, speed, size, finished).

`build_subtitle_command(source, analysis, stream_index, output, ...)`
converts one text subtitle stream (SubRip, ASS, WebVTT, `mov_text`) from a
video or a subtitle file into `webvtt`, `ass` or `srt`. Picture subtitles
cannot become text and are refused.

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
- **Read-only:** analysis never writes to media files. FFmpeg commands open
  the original only as input; their output directory (or subtitle file) must
  exist outside every library root, also through symbolic links, and a
  subtitle target must not be a link.
- **Filter arguments:** the subtitle renderer gets the file name quoted and
  escaped for both levels of FFmpeg's filtergraph syntax (tested with `:`,
  quotes, brackets, commas, semicolons, `=`, `%` and backslashes). Output
  directories containing `%` are refused, because FFmpeg's HLS muxer expands
  `%d` anywhere in segment paths.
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
| `MediaCommandError` | `media_command_invalid` | The decision does not fit the file (missing stream, seek past the end, burn-in without transcode, unknown encoder) |
| `TranscodeError` | `media_transcode_failed` | FFmpeg ran and failed; `detail` holds its last error lines |

All derive from `MediaError` and carry `message` and an optional `detail`.

## Test media

Tests never use committed media files. `tests/fixtures/media/catalog.py`
describes 22 short files built from FFmpeg `lavfi` sources: H.264/AAC MP4,
HEVC Matroska with two audio tracks, SRT and ASS subtitles and chapters,
VP9/Opus/WebVTT WebM, ProRes/PCM MOV, M4V with `mov_text`, interlaced MPEG-2
TS, MPEG-4/MP3 AVI, HDR10 and HLG HEVC, H.264 with PGS picture subtitles
(written by `tests/fixtures/media/pgs.py`, since FFmpeg cannot create PGS),
a rotated phone-style clip, MP3 with cover art, FLAC, ALAC, WAV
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
`ffprobe` on `PATH` (FFmpeg 6.1 with libx264, libx265, libvpx, libsvtav1,
libopus, libmp3lame, libzimg and libass, as packaged by Ubuntu 24.04) and a
font for the subtitle renderer. The command tests run every plan against the
fixtures: remux, direct stream, all four video and six audio encoders, tone
mapping, HDR10/HLG passthrough, deinterlacing, rotation, Dolby Vision
signalling (a test adds the configuration box to an HDR10 file), seeking,
text and picture subtitle burn-in (checked on decoded pixels) and subtitle
conversion. Outputs are validated through the playlist with FFprobe and by
analysing the joined segments.

## Limitations

- HDR10+ detection reads the first frame only; titles that start without
  dynamic metadata are reported as HDR10. Dolby Vision and HDR10+ parsing is
  tested with recorded FFprobe output, because the test FFmpeg cannot encode
  either.
- WebM is told apart from Matroska by the `.webm` extension, because both use
  the same demuxer and FFprobe does not report the EBML document type.
- FFprobe's default probe size (5 MB) and analysis duration (5 s) are used;
  MPEG-TS recordings whose streams start late may need larger values later.
- Commands use software encoders only; hardware encoders come with M5.
  Software tone mapping is CPU-heavy, and Dolby Vision profile 5 (no HDR10
  base layer) tone mapped this way shows wrong colours.
- Picture subtitles burned into video that stays HDR are not adapted to PQ
  brightness and look too bright. Their canvas is centred horizontally and
  aligned to the bottom when it differs from the frame size (cropped films).
- After a seek, copied video starts at the keyframe at or before the seek
  point and copied audio with the packet stored next to it (up to about
  0.1 s early); transcoded streams start exactly. A picture subtitle cue that
  began before the seek point is not shown.
- HDR10 mastering display and light level metadata are written by x265 only;
  SVT-AV1 and VP9 outputs carry the BT.2020/PQ colour signalling without it.
- Dolby Vision is tested for its signalling (configuration box and sample
  entry); the test files carry no Dolby Vision metadata of their own.
- FFmpeg writes an EVENT playlist that grows while it runs; the playlist that
  lists the whole film for seeking, the master playlist and session cleanup
  belong to the transcode sessions (M8).
