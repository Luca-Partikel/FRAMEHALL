# FRAMEHALL Media Engine

Package `framehall.media`: media analysis, playback decisions, the FFmpeg
commands for HLS streaming and subtitles, hardware encoder detection, and the
building blocks of the stream URLs (file serving, segment plans, playlists),
and the stream router and transcode jobs of playback sessions
([ADR-0009](../../../../docs/adr/0009-media-engine.md), work packages M1–M9
in [TASKS.md](../../../../docs/TASKS.md)).

| Work package | State | Maturity |
| --- | --- | --- |
| M1 test media generator | IN_REVIEW | tested |
| M2 FFprobe analysis | IN_REVIEW | tested (not yet wired into library import; that is M6) |
| M3 playback decision | IN_REVIEW | tested (no API endpoint yet; that comes with M6–M9) |
| M4 FFmpeg command builder | IN_REVIEW | tested with software encoders (sessions and endpoints are M7–M9) |
| M5 hardware acceleration | IN_REVIEW | tested with simulated GPUs and a fake FFmpeg; not yet run on real GPUs; settings storage and the admin API come with M6–M9 |
| M7/M8 groundwork: segment plans, playlists, codec strings, byte ranges | IN_REVIEW | tested against FFmpeg's output; endpoints and sessions wait for the job framework and libraries (B5, B9, B10) |
| M7 file serving and keyframe index | IN_REVIEW | tested (opening at use time, Direct Play responses, MP4/Matroska index checked against FFprobe); the stream router waits for the playback session table (B10) |
| M8 restartable HLS runs: keyframe pieces, stream layout, joined segments | IN_REVIEW | tested against FFmpeg (restarted runs on MP4 and Matroska fixtures) |
| M9 stream router, `media.stream` job, sweep, subtitles | IN_REVIEW | tested end to end on Backend's playback sessions (Direct Play, remux, transcode, seeks served from several runs, WebVTT subtitles from SRT, ASS and mov_text); the cache budget follows |
| M9 offline download copies (`media.download`) | IN_REVIEW | tested with real FFmpeg (HEVC and H.264 copies, copied video, AAC tracks, mov_text with forced flags, unwanted and failed copies, sweep); Backend's downloads call it |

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
| Video transcode | One filter chain: `bwdif` deinterlacing, `zscale` + `tonemap` (Hable) to BT.709 SDR (resizing in the first `zscale` step unless picture subtitles are drawn), picture subtitles overlaid, `scale`, text subtitles rendered with libass, `fps`, then 8-bit or 10-bit 4:2:0 |
| Encoders | `libx264`, `libx265` (HDR10 with mastering display and light level, or HLG), `libsvtav1`, `libvpx-vp9`; target bitrate with an equal peak and a two-second buffer (SVT-AV1: target only); keyframes forced on every segment boundary, closed GOPs |
| Audio copy | `-c:a copy`; AAC from MPEG-TS loses its ADTS headers (`aac_adtstoasc`) |
| Audio transcode | `aac`, `libopus`, `libmp3lame`, `ac3`, `eac3`, `flac` with an explicit channel layout (Opus refuses FFmpeg's default 4.0 and the common 5.1(side) layouts), sample rate and bitrate |
| Muxing | `-f hls -hls_segment_type fmp4 -hls_playlist_type event -hls_flags independent_segments+temp_file`, no source tags or chapters |

Seeking (see "Restarting after a seek"): for encoded video,
`HlsOptions.start_segment` starts FFmpeg at that segment's time (`-ss` before
the input) and keeps the film's time in the output (`-start_number`,
`-output_ts_offset`). For copied video, `HlsOptions.gop_start` (`GopStart`:
keyframe ordinal and time) cuts at every keyframe (`gop_000000.m4s`, …,
numbered by keyframe) and keeps the source timestamps (`-copyts
-start_at_zero`, seeking by timestamp just before the keyframe). Every
fragment carries absolute decoding times (`movflags=+frag_discont`), and all
output times are moved by `HLS_TIMELINE_OFFSET` (1 s): B-frames give the
first packets negative decoding times, which FFmpeg would otherwise shift in
a run that starts at 0 only, so pieces of different runs would not fit
together. Text subtitles stay in sync after a seek. Rotated video
(phones) is turned upright when transcoded and keeps its rotation flag when
copied. `EncodingOptions` sets the speed preset (`speed`, `balanced`,
`quality`) and encoder threads. With `progress=True`, FFmpeg writes progress
blocks to stdout; `ProgressParser` turns them into `FfmpegProgress`
(position, frames, speed, size, finished).

`build_subtitle_command(source, analysis, stream_index, output, ...)`
converts one text subtitle stream (SubRip, ASS, WebVTT, `mov_text`) from a
video or a subtitle file into `webvtt`, `ass` or `srt`. Picture subtitles
cannot become text and are refused.

## Hardware acceleration

`hwaccel.py` lets FFmpeg encode on the GPU with VAAPI (Intel and AMD), Intel
Quick Sync (QSV) or NVIDIA NVENC. Decoding, deinterlacing, tone mapping,
subtitle rendering and scaling stay on the CPU; the frames are uploaded just
before the encoder, so every M4 feature works unchanged with any encoder.

| Acceleration | Encoders | Device | Upload and options |
| --- | --- | --- | --- |
| `vaapi` | `h264_vaapi`, `hevc_vaapi`, `av1_vaapi` | render node, e.g. `/dev/dri/renderD128` | `format=nv12` or `p010le`, `hwupload`; forced keyframes become IDR frames |
| `qsv` | `h264_qsv`, `hevc_qsv`, `av1_qsv` | Intel render node (opened through VAAPI) | `hwupload=extra_hw_frames=64`, `-preset veryfast/faster/medium`, `-forced_idr 1` |
| `nvenc` | `h264_nvenc`, `hevc_nvenc`, `av1_nvenc` | GPU index (`0`, `1`, …) | `format=yuv420p` or `p010le`, `-preset p2/p4/p6`, `-rc vbr`, `-forced-idr 1`, `-gpu N` |

**Detection.** `detect_hardware(tools)` lists render nodes in `/dev/dri` (vendor
and kernel driver from sysfs) and NVIDIA GPUs (`/dev/nvidiaN`, driver
version from `/proc/driver/nvidia/version`),
checks whether the server may open them, asks FFmpeg which encoders and
hardware methods it was built with, and runs a ten-frame test encode of a
generated 720p picture for H.264, HEVC (8 and 10 bit) and AV1 (8 and 10 bit)
on every acceleration. Each check ends `working`, `failed` (with FFmpeg's last
error lines), `not_built`, `no_device` or `no_permission` (the server's user
is not in the device's group). A hung driver is stopped after 20 seconds.
The `HardwareReport` is a JSON-serialisable model for storage and the
administration screen; it reports, and never installs or changes, drivers.

**Settings and fallback.** `HardwareSettings` holds the acceleration (default
`none`, so the CPU), an optional device and `allow_cpu_fallback` (default
on). For each transcode:

```python
from framehall.media import (
    TranscodeError,
    TranscodeSettings,
    build_hls_command,
    choose_video_encoder,
    cpu_fallback,
    decide_playback,
    preferred_video_codecs,
    run_ffmpeg,
)

codecs = preferred_video_codecs(settings, report)
decision = decide_playback(analysis, client, request, TranscodeSettings(video_encoders=codecs))
plan = decision.video
encoder, reason = choose_video_encoder(
    plan.codec, ten_bit=plan.bit_depth == 10, settings=settings, report=report
)
command = build_hls_command(..., video_encoder=encoder)  # reason: why the CPU stands in
try:
    await run_ffmpeg(command, time_limit=...)
except TranscodeError:
    if (software := cpu_fallback(encoder, settings)) is None:
        raise
    await run_ffmpeg(build_hls_command(..., video_encoder=software), time_limit=...)
```

`choose_video_encoder` uses the GPU only when the report has a working check
for that codec, bit depth and device, and otherwise returns the CPU encoder
with a readable reason (for example "10-bit hevc encoding with vaapi failed
the test encode: …"). With fallback off it raises `HardwareUnavailableError`
instead. `preferred_video_codecs` offers the codecs the hardware encodes
(HEVC, AV1, then H.264); without working hardware only H.264, because CPU
HEVC and AV1 are too slow for live streams. Device names are validated (render
nodes `/dev/dri/renderD<n>`, GPU indexes of one or two digits) before they
reach an FFmpeg argument.

## Segments, playlists and byte ranges

Building blocks for the streaming endpoints and transcode sessions (M7–M8),
usable before those exist.

**Segment plans** (`segments.py`). A player loads a full-length playlist
before FFmpeg has written it, so FRAMEHALL must know every segment's start in
advance, exactly as FFmpeg will cut:

- Transcodes force a keyframe on each boundary: `fixed_segment_plan(duration,
  segment_seconds)`.
- Copied video can only be cut at the source's keyframes.
  `read_keyframes(path, stream_index, allowed_roots=...)` lists them (see
  "Keyframe index" below) and the result is stored with the version. Then
  `keyframe_segment_plan(index, end=..., segment_seconds=...)` starts a
  segment at the first keyframe at or after the next multiple of the target
  length, counting one multiple per segment (after a long GOP the next
  keyframe cuts at once), as FFmpeg's HLS muxer does. `end` is the file's
  start time plus its duration. Copy runs write one piece per keyframe, and
  a segment is served as its pieces joined, so any keyframes can bound a
  segment; `with_streams=(audio,)` only matters for runs that let FFmpeg
  cut segments itself, where audio that starts earlier moves the
  boundaries.

**Playlists** (`playlists.py`).
- `media_playlist(plan)` writes a VOD playlist (version 7, `EXT-X-MAP`,
  independent segments, `EXT-X-ENDLIST`) with the same segment names as
  FFmpeg.
- `master_playlist(variants, subtitles)` writes `EXT-X-STREAM-INF` with
  `BANDWIDTH`, `AVERAGE-BANDWIDTH`, `CODECS`, `SUPPLEMENTAL-CODECS` (Dolby
  Vision profile 8), `RESOLUTION`, `FRAME-RATE` and `VIDEO-RANGE`, plus a
  WebVTT subtitle group with BCP 47 languages (`deu` becomes `de`) and forced
  flags.
- URIs and names are checked or cleaned, so a URI can never inject a playlist
  line.

**Codec strings** (`fmp4.py`). `codec_strings(init_segment)` reads them from
the decoder configuration records in FFmpeg's `init.mp4` (avcC, hvcC, dvcC or
dvvC, av1C, vpcC, esds), not from analysis guesses. For example, x265 writes
the constraint flags `90`, not the `B0` of Apple's examples, so its Main
string is `hvc1.1.6.L60.90`. Dolby Vision profile 5 becomes `dvh1.05.LL`.
Profile 8 becomes its HEVC string plus `dvh1.08.LL/db1p` (`db4h` for an HLG
base). Audio strings are `mp4a.40.2`, `mp4a.40.5`, `mp4a.40.29`,
`mp4a.40.34` (MP3), `ac-3`, `ec-3`, `opus`, `fLaC` and `alac`. The parser
checks every size and refuses init segments over 1 MiB.

**Byte ranges** (`ranges.py`). `parse_range(header, size)` serves Direct Play
by RFC 9110:
- It returns the one range to send as 206 (open-ended and suffix ranges
  included, the end clipped to the file).
- It returns `None` to send the whole file as 200: no header, another unit,
  several ranges, or a malformed header.
- It raises `RangeNotSatisfiableError` (416) for a range past the end.

`if_range_matches` implements `If-Range` with strong ETag comparison.

**Keyframe index** (`containers.py`). Reading every packet takes minutes for
a large remux on a network share. `read_keyframes` first reads the
container's own index, a few hundred kilobytes at most:
- MP4/MOV: the sync sample table with decoding times, composition offsets and
  the edit list, applied as FFmpeg does. Only an optional empty edit plus one
  edit that delays (not cuts) the media is accepted; fragmented files,
  several edits and other rates fall back.
- Matroska/WebM: the `Cues` element (found through the SeekHead or before the
  first cluster), with the stream index mapped to tracks that carry a codec.

The index is trusted only when FFprobe finds exactly the same keyframes in
three packet windows (the start and two indexed keyframes further in, each
about three GOPs long, 6 to 40 seconds). A wrong track, an offset or sparse
Cues fail that check and the full packet scan runs instead; MPEG-TS, AVI and
other containers always use the scan. `KeyframeIndex.source` says which one
was used. `use_index=False` forces the scan.

The index comes from a file anyone with access to a library can write, so
reading it is bounded (Security M7-1, M7-2): entry counts are checked against
the box and against fixed caps (5 million samples, 1 million keyframes)
before anything is read; tables are packed arrays of four bytes per value and
only the keyframes get a time; and every call stops at 2 million box and
element headers (all nesting levels together), 40 million table entries or 20
seconds. The largest tables accepted (80 MiB) take about 140 MiB of memory
and 2 seconds; anything beyond falls back to the packet scan, which runs
under FFprobe's time limit. `read_keyframes` belongs in a worker job, never
in a playback request.

### Restarting after a seek (M8)

A player loads the full-length playlist and may ask for any segment. When
it is far ahead of the running FFmpeg, the worker starts another run at
that segment, and segments from both runs must fit together.
`StreamLayout` (`layout.py`) keeps one stream's files in the transcode cache:

```text
<stream>/init.mp4                  published once, served with every segment
<stream>/run_0000/run.json         number, first piece, first servable piece
<stream>/run_0000/gop_000000.m4s   copied video: one piece per keyframe
<stream>/run_0001/segment_00012.m4s  encoded video: one piece per segment
```

- The worker calls `create_run(piece)` and starts FFmpeg with
  `run.hls_options(...)` in `run_directory(run)`; every run has its own
  directory, so runs never touch each other's files. A stream keeps at most
  `MAX_RUNS` (8) runs: the worker removes one with `remove_run(run)` before
  it starts another. The API lists the runs with `runs()`; no database row
  follows them.
- A piece exists only when it is complete (FFmpeg writes `.tmp` and renames).
  `find_piece(runs, piece)` names the oldest run allowed to serve it;
  `open_pieces(pieces)` opens a segment's pieces across the runs, and
  `wait_for_pieces(pieces, ...)` waits until it can and gives up after a
  time limit or when nothing is running (`SegmentNotReadyError`). The caller
  owns the open files.
- `segment_pieces(plan, segment, keyframes)` names the pieces of a planned
  segment; `JoinedFilesResponse` (`serving.py`) sends them joined.
- `publish_init(run)` (worker side) copies the first complete, parseable
  init segment of at most 1 MiB to `<stream>/init.mp4` once; later runs
  never replace it. The API opens it with `open_init()`.
- FFmpeg, which parses hostile media, writes the stream directory, so no
  lookup follows a link: the stream directory, each run directory and each
  file are opened relative to the directory above them (`O_NOFOLLOW`,
  `dir_fd`). Pass `root=` (the transcode cache) to cover the directories
  between it and the stream too. A file opened before its run is replaced
  keeps its contents. Only the newest `MAX_RUNS` run directories are read,
  and a run record must hold whole numbers that match its directory.

Copied video: the first piece of a run that starts after a seek lacks the
audio packets stored before its keyframe. `RunStart.for_piece` therefore
starts such a run one keyframe early and serves it only from the next piece
(`valid_from`). From there on, tested on the fixtures: an MP4 source gives
packets identical to the first run's, and the same init segment; Matroska,
whose timestamps are whole milliseconds, differs by at most 1 ms, because
each run rebuilds times from frame durations starting at its own first
packet. A stream served from a stopped first run and a restarted one decodes
without an error.

Encoded video has a forced keyframe at every segment start: a run starts at
the segment itself and all of its segments are valid. Its timestamps agree
with another run's within about one frame.

`run_stream(layout, piece, ...)` (`runner.py`, transcode worker) creates the
run, starts FFmpeg with progress output and publishes the init segment as
soon as the first piece exists. `stream_ffmpeg()` stops FFmpeg when it
reports no progress for `STALL_SECONDS` (120 s), when the job is cancelled,
or when it prints anything but progress lines; a failure carries FFmpeg's
cleaned standard error.

## Streaming playback sessions (M9)

`framehall.media.streaming` connects the building blocks to Backend's
playback sessions (`framehall.playback`). The package root never imports it,
because `framehall.playback` imports `framehall.media`.

**Core** serves `/api/v1/stream/{session}/{token}/...` (`streaming/router.py`,
left out of the OpenAPI document: players get the URLs from
`POST /api/v1/playback/sessions`):

| Path | Answer |
| --- | --- |
| `file.<ext>` | Direct Play: the version's file through `open_media_file` below the pinned roots, with `Range`, `If-Range`, `If-None-Match` |
| `master.m3u8` | One variant: codecs from the published init segment (waits for the first run), bandwidth, resolution, frame rate, video range |
| `video.m3u8` | The full-length playlist of the session's frozen plan (`private, no-store`) |
| `init.mp4` | The stream's published init segment |
| `segment_NNNNN.m4s` | One planned segment, its pieces joined (`JoinedFilesResponse`) |
| `subtitles/<index>.vtt` | Both kinds of session: a text subtitle stream of the file as WebVTT (see "Subtitles" below) |
| `subtitles/<index>.m3u8` | HLS: a playlist of that one WebVTT file, listed in `master.m3u8` as a `SUBTITLES` rendition |
| `audio/<index>.m3u8`, `audio/<index>/init.mp4`, `audio/<index>/segment_NNNNN.m4s` | HLS with audio renditions: one audio stream of the file (see "Audio renditions" below) |

- The token is checked first (`resolve_stream_request`, with the miss
  limit per client), before any file access. Every refusal is one `404`
  `stream_not_found`: unknown or ended session, wrong token, wrong kind
  of session, a segment outside the plan, a version that is not analysed,
  a changed file (which also ends the session with `file_changed`), and
  any other path. Only `GET` and `HEAD`.
- `last_request_at` is written at most every 30 s.
- At most `REQUESTS_PER_SESSION` (6) requests per session are open at once,
  counting both answers being sent and requests that wait. A request past
  that ends the session's request that moved least recently (the answer
  that sent nothing for longest, or the request that waited longest) and
  takes its place (log `stream_request_ended` with `idle_seconds`).
  - Why: AVPlayer reaches Core through Caddy over HTTP/2 and leaves older
    range requests of a file open. They stall under flow control instead of
    closing, so refusing the newest request refused the read the player
    needed (sound or picture dropping out while the rest played on).
  - An ended answer stops short of its `Content-Length` and Uvicorn closes
    the connection (it logs "ASGI callable returned without completing
    response"); Caddy then ends that request at the player, which asks
    again if it still wants those bytes. An ended waiting request answers
    `503` `stream_busy` with `Retry-After: 1`.
  - An ended request counts until it has let go of its files. While six
    ended requests of a session are still letting go, a new request gets
    that `503` itself (log `stream_session_busy`): a session never holds
    more than twelve requests.
- A segment whose pieces are missing waits at most `MAX_WAIT_SECONDS` (30),
  then `503` `stream_not_ready`.
  - While it waits it polls from the first missing piece and opens the
    pieces once they all exist.
  - Once a second it looks at the session's run. It waits for a run that
    starts at or before the missing piece and will reach it soon (120 s of
    media for copied video, 18 s for transcodes, measured from how far the
    run has written).
  - Otherwise it asks for a new run at that piece (`request_run`). That
    cancels the current run, under a lock on the session row, so two
    requests of one seek share a run.
  - A request asks at most twice, and never replaces a run that another
    request started.
  - A replaced run keeps its worker slot until it notices and stops. While
    one is still stopping, the session starts no further run: the request
    asks again a second later, or answers `503 stream_not_ready`. Fast
    seeking therefore holds at most two worker slots per session (Security
    SR-1).
- Core never writes the transcode cache (mounted read-only).

The **transcode worker** owns the cache (`streaming/jobs.py`, queue
`transcode`):

- `media.stream` (one attempt, no retries) runs FFmpeg for one session from
  one piece to the end of the file (`run_stream`).
  - Before it starts, it checks that the session is live and still points at
    this job, and that the file is unchanged (otherwise `file_changed`). It
    also checks that the library folder is inside the configured media
    folders.
  - It creates the stream folder without following links, and removes the
    run farthest from the seek when the stream has `MAX_RUNS`.
  - It marks the session `active` once the init segment is published.
  - Every 2 s it checks that the session still wants the run, and stops
    FFmpeg when the session ended, was deleted, or got another run (a
    deleted account removes the row without cancelling the job).
  - When FFmpeg fails, the session ends as `failed` with the error code.
  - Copy runs go first (priority 10).
- `media.stream.sweep` ends stale sessions (`end_stale_sessions`). It then
  deletes the stream folders, named by session id, of sessions that are not
  live.
  - A folder is deleted only once it is 2 minutes old.
  - Links are removed, never followed, and folders are deleted through
    descriptors.
  - The sweep queues itself every minute while sessions are live or folders
    are left. Starting an HLS session queues it too.
- `start_first_run` is registered with `set_run_starter` when the module is
  imported (API through the router, workers through `JOB_MODULES`). It
  queues the run at the segment that holds the session's start position.
- Copied video whose keyframes are dense needs too many pieces per segment.
  `densest_segment(plan, keyframes)` above `MAX_PIECES_PER_SEGMENT` (64)
  means the session should be planned as a transcode:
  `decide_playback(..., copy_video=False)` gives
  `video_keyframes_too_dense`. The router answers a segment of more pieces
  with the stream `404` (logged as `stream_segment_too_dense`) before it
  opens any file.

### Subtitles

Text subtitle streams (SubRip, ASS/SSA, mov_text, WebVTT inside the file)
are served as WebVTT for both kinds of session (`streaming/subtitles.py`).
Picture subtitles (PGS, VobSub, DVB) are only burned into a transcode.

- **Conversion** (job `media.subtitles`, transcode queue, priority -10,
  below the stream runs, two attempts, 1 h). Reading a file for its
  subtitles means reading all of it, so one FFmpeg pass converts every text
  stream of the file (`build_subtitles_command`). FFmpeg stops writing a
  file just past 16 MiB (`-fs` per output). The worker writes into
  `subtitles/<version>/.work-<job>/` below the transcode cache, checks each
  file (WebVTT, at most 16 MiB) and renames the folder to
  `subtitles/<version>/<key>/` in one step. `key` comes from the file's
  fingerprint, so a changed file is converted again.
  - A key folder is complete as soon as it exists. A stream without a file
    in it could not be converted, and the router answers `404` for it.
  - When FFmpeg fails, an empty key folder is published: the file's
    subtitles are not offered again until the file changes. A missing file,
    a library folder outside the media folders or a timeout publish
    nothing. The same state of the file is then not converted again for an
    hour (`SUBTITLE_FAILURE_PAUSE`), and requests answer `404` meanwhile.
- **Limits** (Security SB-1). Each conversion reads a whole file, and any
  viewer can ask for one, so `request_subtitles` (under an advisory lock)
  allows at most 2 conversions queued or running per server and 1 per
  account; the job's creator is the account. Joining the conversion of the
  same file is always possible. A conversion does not start, and stops
  FFmpeg within 10 s, once no live session plays the file
  (`skipped: no_session`). A session ended by replacing it therefore
  frees its account's place quickly.
- **Timeline.** FFmpeg shifts the cues by the file's start time, as the HLS
  runs do (`-start_at_zero`). Every file starts with
  `X-TIMESTAMP-MAP=MPEGTS:90000,LOCAL:00:00:00.000`, which puts cue time 0
  at media time 1 s (`HLS_TIMELINE_OFFSET`). Browsers playing the original
  file ignore the header.
- **Serving.**
  - `subtitles/<index>.vtt` waits at most 30 s for the conversion, then
    answers `503 stream_not_ready` with `Retry-After: 2`. The request queues
    the conversion itself, once per state of the file, and counts as one of
    the session's 6 open requests. While the limits are reached, it asks
    again every second without queueing. Players must retry a `503`; a
    browser `<track>` does not do that by itself.
  - When the conversion is over without a file, it answers `404`.
  - `text/vtt; charset=utf-8`, with the same cache and security headers as
    the other stream files.
- **HLS.** `master.m3u8` lists every text stream as a `SUBTITLES`
  rendition (`subtitles/<index>.m3u8`, a single-segment VOD playlist of
  the whole duration):
  - names are the stream title, else the language tag, made unique (in
    linear time). File tags are untrusted (Security SB-2): names keep no
    control, format (bidi), separator, private-use or surrogate characters
    and no `#`, since some players split lines at U+2028 or find tags
    inside a line, and have at most 128 characters;
  - a forced stream is `FORCED=YES` and `AUTOSELECT=YES`;
  - the stream the player chose in the session request is `DEFAULT=YES`.

  A player that draws subtitles itself from the WebVTT URLs (the Apple apps
  place them per profile) sends `request.subtitle_renditions: false`: the
  master playlist then lists none, so the system player adds no menu of its
  own. The `.vtt` URLs stay available.

  An HLS session on a file with text subtitles queues their conversion
  5 s after its first run, so they are usually ready when the player asks;
  past the limits it leaves that to the player's request. Requesting a
  subtitle playlist queues it too.
- **Sweep.** The stream sweep also removes subtitles of files that are gone
  (after 2 minutes), of earlier states of a file, and work folders older
  than 2 hours. Names that are not version ids are left alone, and links
  are removed, never followed.

### Audio renditions

HLS players switch audio tracks with the system's own menu when the master
playlist lists each audio stream as an `AUDIO` rendition, without a new
session (Direct Play files have their tracks already).

- **Decision.** For an HLS session of a file with video and several audio
  streams, `PlaybackDecision.audio_renditions` plans the other streams, in
  file order, next to the chosen one (`audio`), at most
  `MAX_AUDIO_RENDITIONS` (8) audio streams in all. A stream the client plays
  and HLS carries is copied, any other one is encoded like the chosen one
  would be; a stream no encoder can deliver is left out. The bandwidth
  counts the video and the largest audio stream. Players that switch by
  starting a new session send `request.audio_renditions: false`.
- **One run, every track.** FFmpeg maps the chosen stream and then the
  renditions into the same fMP4 output (per-stream options `-c:a:N`, ...),
  so every piece holds one fragment with the video and each audio track,
  cut at the same keyframes. Seeks, runs and the piece layout do not
  change.
- **One track per answer.** With renditions, `init.mp4` and the segments
  carry the video track only, and `audio/<index>/...` one audio track.
  Core cuts them out of the pieces when it serves them
  (`demux.py`): `track_init` keeps one track of the init segment and
  marks it enabled (FFmpeg enables only the default audio track);
  `track_parts` keeps the piece's `styp`, writes one `moof` with that
  track's fragment (data offsets rewritten) and an `mdat` header, and
  sends the samples as byte ranges of the piece (`JoinedFilesResponse`
  with `parts`). Segment indexes (`sidx`) are left out. The tracks of the
  init segment must be the video and then the session's audio streams, or
  every answer is the stream `404`.
- **Master playlist.** One `AUDIO` group (`GROUP-ID="audio"`) that every
  variant names: the chosen stream is `DEFAULT=YES`, commentary is
  `AUTOSELECT=NO`, an audio description has
  `CHARACTERISTICS="public.accessibility.describes-video"`; `CHANNELS` is
  the delivered channel count. Names are the stream title, else the
  language tag, cleaned and made unique like subtitle names. `CODECS`
  lists the video codec and each audio codec once.
- **Safety.** The pieces come from FFmpeg reading hostile media, so the
  cutting trusts no size: every box is checked against its parent and the
  file, only FFmpeg's layout is accepted (`default-base-is-moof`, a data
  offset in each track run, no `saio`/`senc`), a run's samples must lie
  inside the fragment's `mdat`, at most 256 top-level boxes per piece and
  4 MiB per `moof` are read, and the init segment is at most 1 MiB.
  Anything else is refused (`MediaProbeError`, answered as the stream
  `404` and logged as `stream_piece_unreadable` or
  `stream_init_unreadable`).

## Offline download copies

Backend's downloads of quality `high`, `medium`, `low` or `compatible`
(contract section 5) are MP4 copies made by the transcode worker
(`streaming/copy_jobs.py`, `streaming/copy_cache.py`, `copies.py`).

- **Plan** (`plan_copy`). The film's video fits a box of 1920x1080 (`high`
  and `compatible`), 1280x720 (`medium`) or 854x480 (`low`), up to 60 fps
  (30 for `compatible`). `high`, `medium` and `low` are HEVC tagged `hvc1`,
  `compatible` is H.264 High. HDR10 and HLG stay HDR in HEVC at 10 bits
  when the client plays them; everything else is tone mapped to SDR 8-bit.
  Video that already fits (codec, size, frame rate, at most 1.5 times the
  quality's bitrate, no interlacing or rotation) is copied, not encoded.
  Every audio track becomes AAC-LC in stereo, or 5.1 when the source has
  more than two channels and the client plays 5.1; AAC-LC that fits is
  copied. Text subtitles become `mov_text`; picture subtitles are left out
  and listed in `omitted_subtitles`. A file without a known duration gets no
  copy, since a copy cut short could not be told from a whole one.
- **Key.** `copy_key` hashes the version, the file's state (size and
  modification time) and the plan: downloads of the same copy by several
  profiles share one file, and a changed file never reuses an old copy.
- **Queueing** (`request_download_copy`, called by Core). A published copy
  is ready at once. Otherwise the active job for the key is joined, or a new
  one queued (`created_by` the account), within 10 copies per account and 50
  per server, and not within an hour of a failed one. Requests and the sweep
  share the advisory lock `FHMC`.
- **Making** (`media.download`). Copies have a queue of their own,
  `copies`, which the transcoder runs one at a time, so they never take a
  stream's slot; FFmpeg runs under `nice -n 10`, with keyframes every 4 s,
  `-movflags +faststart` and a size limit of three times the expected size
  (2 to 200 GiB). The job needs twice the expected size plus 1 GiB free;
  when the bitrates are unknown, the file's own size is the expected size.
  The jobs view shows neither who asked for a copy nor its file
  (`personal`, Security DC-1).
  It asks Backend's reporter every 30 s whether a download still wants the
  copy and stops when none does, and reports progress about once a second.
  The copy is checked with FFprobe (one video track, the planned audio and
  subtitle tracks, at most 2 % or 5 s shorter than the file, because FFmpeg
  ends without an error at the size limit), then its subtitle tracks are
  marked and the work folder `downloads/.work-<job>` is renamed to
  `downloads/<key>`. The file is readable by its owner only.
- **Subtitle flags.** FFmpeg enables the first subtitle track of an MP4 and
  writes the forced flag as a `kind` box only. `mark_subtitle_tracks`
  rewrites the copy's `moov` in place: every subtitle track is disabled
  (players show it when chosen), and forced tracks get the `tx3g` display
  flag `0x40000000` that Apple's players read.
- **Reporter.** Backend registers a `CopyReporter` with `set_copy_reporter`:
  `wanted`, `wanted_keys`, `progress`, `ready` and `failed`, all keyed by
  copy key; the job commits after each call. Without one, copies are still
  made and the sweep keeps every copy.
- **Failures.** FFmpeg is stopped after 11.5 hours (`copy_timeout`), before
  the job's 12 hour limit. Media errors are reported to the downloads at
  once; any other error is tried again and reported as `copy_failed` after
  the last attempt.
- **Serving.** Core opens a copy with `open_download_copy` (descriptors,
  no links followed, a regular file with one name only) and sends it with
  the same `ETag` rule as library files. Copies carry no tags of their
  file (`-map_metadata -1`, no chapters, no titles), only track languages,
  since several accounts share them.
- **Sweep** (`media.download.sweep`, hourly). Removes copies whose key no
  download wants and work folders older than 13 hours (longer than the 12
  hour job limit). Other names are left alone; links are removed, never
  followed, also one in place of the `downloads` folder.
- **Memory.** A copy that encodes video uses the same FFmpeg filters and
  encoder settings as a live transcode, under the transcoder's shared memory
  and process limits (see Limitations for measured figures); a copy of
  copied video uses little memory.

## Joining language versions (Source Manager)

MediathekView often lists a film twice, as the German version and as an
original version. The Source Manager joins such pairs into one MP4 file in
its download job, with these helpers (`commands.py`):

- `stream_hash(fd, time_limit=..., stream_index=None)` returns a SHA-256
  over the packets of one stream (by default the first video stream), from
  FFmpeg's `hash` muxer. Two versions are joined only when their video
  hashes match, so a version with another lead-in never shifts the
  dialogue; equal audio hashes reveal an "original version" whose sound is
  the German one. Packets are hashed as the container stores them (the same
  video in MP4 and MPEG-TS differs), and timestamps are not part of the
  hash.
- `create_joined_file(dir_fd, name)` creates the empty output file: one
  plain `.mp4` name, `O_CREAT | O_EXCL | O_NOFOLLOW` relative to the
  folder's descriptor, owner-only permissions. A name that exists, even as
  a dangling link, is refused.
- `build_audio_merge_command(video_fd, analysis, [MergeAudio(fd, analysis,
  stream_index, language), ...], output_fd, max_file_bytes=...)` copies the
  first video stream (H.264, HEVC, AV1) and 1 to 8 audio streams (AAC,
  AC-3, E-AC-3, MP3, ALAC) without decoding. The first audio stream is the
  default track, which players enable alone; each track carries only its
  language (ISO 639-2/T, else `und`), no titles, tags or chapters. HEVC is
  tagged `hvc1` (Dolby Vision profile 5 `dvh1`), the index goes to the
  front and `-fs` caps the size.

FFmpeg reads and writes only through the caller's descriptors, as
`/proc/self/fd/N` (`FfmpegCommand.pass_fds`, `run_tool(pass_fds=...)`;
the child inherits no other descriptor). A name swapped or replaced by a
link after the caller checked it therefore changes nothing (Security C6,
MG-1). The output must be a new, empty file with one name and none of the
inputs, since FFmpeg truncates it (`-y`). `-fs` stops with status 0, so
callers check the joined file with `analyze_file` before using it.

## Serving files

Library roots are pinned as `MediaRoot` (Security M7-3): `MediaRoot.pin(path)`
takes an absolute path without links and records the directory's device and
inode. Pin the folder the administrator chose, resolved once, when the
library is configured, store its real path, and pin that stored path again
when the server starts (device numbers of network and removable mounts can
change when they are mounted again). A root folder renamed and replaced by a
link is then refused, and so is another folder moved into its place.
`pin_roots()` pins at call time for code that also passes the same paths to
FFprobe by name.

`open_media_file(path, roots)` (`files.py`) opens a library file the way every
stream and download request must (Security LR-2):
1. `resolve_media_file` resolves links and checks the result is a regular
   file; it must lie inside a pinned root's stored path.
2. The root is opened by walking that stored path from `/` with `O_NOFOLLOW`
   on every component, and must still be the pinned directory.
3. The resolved path is opened below it component by component with
   `O_NOFOLLOW`, so a directory or file swapped for a link in between makes
   the open fail instead of leaving the root.
4. The last component opens with `O_NONBLOCK` (a FIFO swapped in cannot hang
   the server) and must be a regular file.

The result holds the descriptor, size, modification time, a strong `etag`
(`"<size>-<mtime_ns>"` in hex) and the `fingerprint` to store with the
analysis. Everything afterwards reads from the descriptor.

`plan_file_reply(...)` (`serving.py`) answers `GET` and `HEAD` without
touching the file: `304` for a matching `If-None-Match`, `206` for one
satisfiable range on `GET` (with `If-Range` absent or matching), `416` with
`Content-Range: bytes */size`, otherwise `200`. `MediaFileResponse` sends
the chosen bytes from the descriptor in 256 KiB reads and closes the file
when the response ends, fails or the player disconnects. The reads run on
worker threads under their own limiter, `media_read_limiter()` with
`MEDIA_READ_THREADS` (16), not FastAPI's default pool: a share that stalls
blocks other playback, never the API (Security M7-4).

The stream router (see "Streaming playback sessions") adds what the
session knows:

- it answers every refusal (bad token, ended session, missing or swapped
  file, a file outside the roots) with the same `404`;
- Backend's log processor masks paths and tokens (ST-1, M7-5);
- it serves only versions that passed analysis (M7-6);
- it caps the requests open at once for each session (M7-4, ST-7), since
  each one holds descriptors.

The responses call `on_close` once, after closing their files, so the router
can free the session's slot. An `AnswerWatch` given to a response (`watch=`)
records when the body last sent bytes (`moved_at`) and lets the router end
the body early (`end()`), also while a send waits for a client that stopped
reading.

Every stream response carries `stream_headers()` (Security ST-6):
`Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`,
`Cache-Control: private` (playlists `private, no-store`), and a type from
`media_content_type()`, which maps media extensions only and never returns an
HTML, script or image type.

`JoinedFilesResponse(files, method=..., content_type=...)` sends complete
files one after another as one body (a segment made of keyframe pieces, see
"Restarting after a seek"), with the summed `Content-Length`, under the same
limiter, and closes every file. Pieces never change once written, so it
answers `200` without ranges. `open_piece(path)` opens a single file
without following a link in its last component; stream files are opened
through `StreamLayout`, which checks every directory as well.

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
- **Open at use:** files that are served are opened with
  `open_media_file()` below pinned roots, which checks containment again
  while opening and then reads only from the descriptor (see "Serving
  files").
- **Bounded index reads:** container indexes are read with fixed caps, one
  work budget and a deadline per call (see "Keyframe index").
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
| `HardwareUnavailableError` | `media_hardware_unavailable` | Hardware encoding is configured, cannot be used for this transcode, and CPU fallback is off |
| `RangeNotSatisfiableError` | `media_range_not_satisfiable` | The requested byte range starts after the end of the file (HTTP 416); `size` holds the file size |
| `CopyNotPossibleError` | `copy_not_possible` | No download copy can be made (no analysed video, or the client plays neither HEVC nor H.264) |
| `CopyCheckError` | `copy_invalid` | FFmpeg's copy lacks planned tracks or is shorter than its file |

All derive from `MediaError` and carry `message` and an optional `detail`.

## Test media

Tests never use committed media files. `tests/fixtures/media/catalog.py`
describes 24 short files built from FFmpeg `lavfi` sources: H.264/AAC MP4,
HEVC Matroska with two audio tracks, SRT and ASS subtitles and chapters,
VP9/Opus/WebVTT WebM, ProRes/PCM MOV, M4V with `mov_text`, interlaced MPEG-2
TS, MPEG-4/MP3 AVI, HDR10 and HLG HEVC, H.264 with PGS picture subtitles
(written by `tests/fixtures/media/pgs.py`, since FFmpeg cannot create PGS),
a rotated phone-style clip, a 32-second H.264/AAC Matroska file with
irregular keyframes and the same in MP4 with B-frames, MP3 with cover art, FLAC, ALAC, WAV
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
analysing the joined segments. The hardware tests build simulated `/dev`,
`/sys` and `/proc` trees and replace FFmpeg with a small script whose
encoders work, fail or hang; the last of them run the real FFmpeg against a
GPU that is not there and check the CPU fallback from detection to a
finished playlist. The segment tests compare the plans with the segments
FFmpeg cuts (remux of the irregular-keyframe file and of HEVC, transcode),
read FRAMEHALL's own playlist back through FFprobe, and check the codec
strings of every encoder and of Dolby Vision outputs; for H.264 and AAC they
equal those in FFmpeg's own master playlist. The keyframe index tests compare
the index with the full scan on every MP4, MOV and Matroska fixture, feed
synthetic MP4 and Matroska structures (edit lists, negative composition
offsets, Cues placement, broken sizes), and check that a sparse, shifted or
wrong index falls back to the scan. The serving tests open files through
links swapped in at the last moment (directory, file, FIFO) and send files
through a real ASGI app, including a disconnect halfway.

## Limitations

- The keyframe index check samples three windows. A Matroska file whose Cues
  miss keyframes only outside those windows would pass, and copy runs would
  then number their pieces differently from the plan. The session runner
  should compare each piece's first timestamp with its keyframe before
  serving it, and read the keyframes again from the packets on a mismatch.

- HDR10+ detection reads the first frame only; titles that start without
  dynamic metadata are reported as HDR10. Dolby Vision and HDR10+ parsing is
  tested with recorded FFprobe output, because the test FFmpeg cannot encode
  either.
- WebM is told apart from Matroska by the `.webm` extension, because both use
  the same demuxer and FFprobe does not report the EBML document type.
- FFprobe's default probe size (5 MB) and analysis duration (5 s) are used;
  MPEG-TS recordings whose streams start late may need larger values later.
- Software tone mapping is CPU-heavy, also when a GPU encodes, and Dolby
  Vision profile 5 (no HDR10 base layer) tone mapped this way shows wrong
  colours. GPU decoding, scaling and tone mapping are not used yet. Measured
  with FFmpeg 6.1.1 on 4 cores, 6 s of 2160p HDR10 HEVC take 5.5 s to 1080p
  H.264 (peak 0.8 GiB; 11.1 s and 1.1 GiB when the frame was resized after
  tone mapping) and 13.9 s to 2160p H.264 (1.8 GiB): a 2160p SDR transcode
  of HDR needs more than 4 cores to keep up.
- Hardware encoding is tested with simulated devices, a fake FFmpeg and the
  real FFmpeg failing to open a missing GPU; no test machine has a GPU. HDR10
  and HLG output from hardware encoders carries the BT.2020 colour tags but
  no mastering display or light level metadata. AMD's AV1 and 10-bit
  support depends on the GPU generation; the test encode decides.
- The container needs the GPU passed through (`/dev/dri`, the render group,
  or the NVIDIA container toolkit) and the VA or oneVPL drivers in the image;
  that belongs to the deployment.
- Picture subtitles burned into video that stays HDR are not adapted to PQ
  brightness and look too bright. Their canvas is centred horizontally and
  aligned to the bottom when it differs from the frame size (cropped films).
- After a seek, playback starts at the start of the segment that holds the
  seek point (a keyframe for copied video). A picture subtitle cue burned in
  that began before a transcode's restart point is not shown.
- HDR10 mastering display and light level metadata are written by x265 only;
  SVT-AV1 and VP9 outputs carry the BT.2020/PQ colour signalling without it.
- Dolby Vision is tested for its signalling (configuration box and sample
  entry); the test files carry no Dolby Vision metadata of their own.
- FFmpeg's own EVENT playlist is never served; players get FRAMEHALL's
  full-length playlist.
- Streaming (M9):
  - Subtitles: only those inside the file. Separate subtitle files next to
    the video are not found by the library scan yet. Converted subtitles
    are kept for as long as the file exists and is unchanged (a film's
    subtitles take a few hundred KiB). ASS styling and positions are lost
    in WebVTT. A player selecting subtitles on a large file on a slow disk
    may get `503` for longer than 30 s on its first request.
  - A transcode runs to the end of the file, without throttling while the
    player is paused.
  - There is no budget for the transcode cache yet; the sweep removes ended
    streams only.
  - The encoder is the CPU one; the hardware settings come with the server
    settings (B7).
  - Every playing HLS session holds one `media.stream` job on the transcode
    queue for as long as its run lasts, and the sweep runs there too. The
    queue's concurrency must cover the session limits, 2 transcodes and 10
    copied streams, plus room for a cancelled run that is still stopping
    after a seek: `transcode=16` (Compose `transcoder` service). Fewer
    slots make sessions past that number wait for a run (`503
    stream_not_ready`) and hold back the sweep.
  - The slot count per session is per Core process.
