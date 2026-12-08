#!/bin/sh
# Checks the media tools that the Media Engine runs from PATH: FFmpeg and
# FFprobe 6 or later with the encoders, filters, muxers and fonts it needs.
# Every check runs the tool for real; nothing relies on build flags.
#
#   - ffmpeg and ffprobe report major version 6 or later
#   - video encoders libx264, libx265, libvpx-vp9 and libsvtav1 encode frames
#   - audio encoders aac, libopus, libmp3lame, ac3 and eac3 encode samples
#   - the chromaprint muxer (libchromaprint) writes an audio fingerprint
#   - HDR to SDR tone mapping with zscale (libzimg) and tonemap works
#   - fontconfig finds fonts without a writable cache directory, and libass
#     draws subtitle text into a frame (the frame changes)
#   - a Matroska file written to scratch space reads back with ffprobe, and
#     the HLS muxer writes a playlist with segments
#
# Usage: deploy/tests/media-tools-check.sh
# deploy/tests/core-image-smoke.sh runs it inside the Core image as the
# container user, with a read-only root filesystem and a tmpfs on /tmp, so
# it also shows that the tools need no writes outside the scratch space.
# It runs on any host with FFmpeg as well.
# Needs: sh, ffmpeg, ffprobe, fc-list, fc-match, grep, sed, mktemp. Writes
# only to a temporary directory and removes it on exit.
set -eu

min_major=6

log() { printf '==> %s\n' "$*"; }
fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
trap 'exit 130' INT TERM

# ffmpeg with quiet output, shown only when the command fails.
run_ffmpeg() {
    label=$1
    shift
    if ! output=$(ffmpeg -hide_banner -nostdin -loglevel error "$@" 2>&1); then
        printf '%s\n' "$output" >&2
        fail "$label"
    fi
    log "ok: $label"
}

for tool in ffmpeg ffprobe; do
    command -v "$tool" >/dev/null 2>&1 || fail "$tool is not on PATH"
    first=$("$tool" -version | sed -n 1p)
    major=$(printf '%s\n' "$first" | sed -n "s/^$tool version n\{0,1\}\([0-9][0-9]*\)\..*/\1/p")
    [ -n "$major" ] || fail "cannot read the $tool version from: $first"
    [ "$major" -ge "$min_major" ] ||
        fail "$tool $major is too old; the Media Engine needs $min_major or later"
    log "ok: $first"
done

video_source=testsrc2=size=320x240:rate=25:duration=0.4
audio_source=sine=frequency=440:sample_rate=48000:duration=0.4

for encoder in libx264 libx265 libvpx-vp9 libsvtav1; do
    run_ffmpeg "video encoder $encoder" \
        -f lavfi -i "$video_source" -c:v "$encoder" -f null -
done

for encoder in aac libopus libmp3lame ac3 eac3; do
    run_ffmpeg "audio encoder $encoder" \
        -f lavfi -i "$audio_source" -c:a "$encoder" -f null -
done

# Audio fingerprints for intro and credits detection: the markers job runs
# `ffmpeg -f chromaprint -fp_format raw`. The muxer exists only in an FFmpeg
# built with libchromaprint; a real run also shows that the library loads.
# Chromaprint needs a few seconds of audio before it emits anything.
run_ffmpeg "chromaprint muxer (libchromaprint)" \
    -f lavfi -i sine=frequency=440:sample_rate=11025:duration=3 -ac 1 \
    -f chromaprint -fp_format raw "$work/fingerprint.raw"
[ -s "$work/fingerprint.raw" ] || fail "the chromaprint muxer wrote no fingerprint"
log "ok: chromaprint fingerprint of $(wc -c <"$work/fingerprint.raw") bytes"

# PQ (HDR10) test frames, tone mapped to BT.709 the way playback does it.
hdr_source="$video_source,format=yuv420p10le,setparams=range=tv:color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc"
tone_map="zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
run_ffmpeg "HDR to SDR tone mapping (zscale, tonemap)" \
    -f lavfi -i "$hdr_source" -vf "$tone_map" -c:v libx264 -f null -

# Fonts: libass finds them through fontconfig. The container user has no
# writable cache directory, so the image must ship an up-to-date font cache;
# otherwise fontconfig reports "No writable cache directories".
if ! fonts=$(fc-list 2>"$work/fc-list.err"); then
    cat "$work/fc-list.err" >&2
    fail "fc-list failed"
fi
if grep -q 'Fontconfig error' "$work/fc-list.err"; then
    cat "$work/fc-list.err" >&2
    fail "fontconfig reported an error"
fi
font_count=$(printf '%s\n' "$fonts" | grep -c . || true)
[ "$font_count" -gt 0 ] || fail "fontconfig finds no fonts"
log "ok: fontconfig finds $font_count fonts; sans-serif is $(fc-match sans-serif)"

# Subtitle burn-in: the same black frame with and without an ASS subtitle.
# If libass finds no usable font, it draws nothing and the frames match.
cat >"$work/check.ass" <<'ASS'
[Script Info]
ScriptType: v4.00+
PlayResX: 320
PlayResY: 240

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,sans-serif,48,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,5,10,10,10,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:05.00,Default,,0,0,0,,FRAMEHALL
ASS

frame_md5() {
    ffmpeg -hide_banner -nostdin -loglevel warning \
        -f lavfi -i color=c=black:size=320x240:rate=25:duration=0.2 \
        "$@" -frames:v 1 -f md5 - 2>>"$work/subtitles.err"
}
if ! plain=$(frame_md5) || ! burned=$(frame_md5 -vf "subtitles=$work/check.ass"); then
    cat "$work/subtitles.err" >&2
    fail "subtitle burn-in failed"
fi
if grep -q -i -E 'fontconfig error|failed to find any fallback|no font' "$work/subtitles.err"; then
    cat "$work/subtitles.err" >&2
    fail "libass could not find a font"
fi
[ -n "$plain" ] && [ "$plain" != "$burned" ] ||
    fail "libass drew no subtitle text (frame unchanged: $plain)"
log "ok: subtitle burn-in with libass draws text"

# Scratch space round trip: write, analyse, package for HLS.
run_ffmpeg "write H.264 and Opus to Matroska" \
    -f lavfi -i "$video_source" -f lavfi -i "$audio_source" \
    -c:v libx264 -c:a libopus -shortest "$work/check.mkv"
streams=$(ffprobe -v error -show_entries stream=codec_name -of csv=p=0 "$work/check.mkv" | tr '\n' ' ')
[ "$streams" = "h264 opus " ] || fail "ffprobe read streams '$streams', expected 'h264 opus '"
log "ok: ffprobe reads the Matroska file (streams: $streams)"

mkdir "$work/hls"
run_ffmpeg "HLS muxer" \
    -i "$work/check.mkv" -map 0:v -c:v copy -f hls -hls_time 1 -hls_list_size 0 \
    -hls_segment_filename "$work/hls/segment-%d.ts" "$work/hls/index.m3u8"
grep -q '^segment-0\.ts$' "$work/hls/index.m3u8" || fail "the HLS playlist lists no segment"
[ -s "$work/hls/segment-0.ts" ] || fail "the HLS muxer wrote no segment"
log "ok: HLS playlist and segment written"

log "PASS: media tools are complete"
