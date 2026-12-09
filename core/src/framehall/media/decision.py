"""Playback decision: how to deliver a file to a client (work package M3).

:func:`decide_playback` is a pure function of the file's analysis, the
client's capabilities, the user's request and the server's transcode
settings. It picks the cheapest mode that works and records every reason
that ruled out a cheaper one:

``DIRECT_PLAY``
    The original file is served unchanged over HTTP range requests.
``REMUX``
    Every selected stream is copied into HLS with fMP4 segments: the
    container (or an incompatible sample entry, or the audio track choice)
    is the only problem. ADR-0009 calls this "Direct Stream (remux)".
``DIRECT_STREAM``
    The video is copied; the audio is re-encoded (and the container changed).
``TRANSCODE``
    The video is re-encoded (for audio-only files: the audio), for example
    for an unsupported codec, HDR tone mapping, a quality limit or burned-in
    subtitles.

Text subtitles are delivered as separate WebVTT (or ASS) files whenever the
client renders those, so they never force a transcode; image subtitles
(PGS, VobSub, DVB) can only be shown embedded during direct play or burned
into transcoded video.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum
from fractions import Fraction

from pydantic import BaseModel, ConfigDict, Field

from framehall.media.capabilities import (
    AudioCodecSupport,
    ClientCapabilities,
    PlaybackRequest,
    TranscodeSettings,
    VideoCodecSupport,
)
from framehall.media.errors import PlaybackNotPossibleError, PlaybackStreamNotFoundError
from framehall.media.models import (
    AudioStream,
    FrameRate,
    HdrFormat,
    MediaAnalysis,
    MediaKind,
    SubtitleStream,
    VideoStream,
)

# Codecs that can be copied into HLS fMP4 segments.
HLS_VIDEO_CODECS = frozenset({"h264", "hevc", "av1", "vp9"})
HLS_AUDIO_CODECS = frozenset({"aac", "ac3", "eac3", "mp3", "flac", "opus", "alac"})
# Audio streams of one HLS session at most, the chosen one included: each one
# is muxed (and maybe encoded) by every run of the session.
MAX_AUDIO_RENDITIONS = 8
_MP4_FAMILY = frozenset({"mp4", "m4v", "m4a", "mov", "3gp"})
_SAMPLE_ENTRIES = {"h264": "avc1", "hevc": "hvc1"}

# Encoder limits (channels, highest sample rate) of FFmpeg's encoders. FFmpeg's
# E-AC-3 encoder, like its AC-3 encoder, writes at most 5.1.
_AUDIO_ENCODER_LIMITS = {
    "aac": (8, 96_000),
    "opus": (8, 48_000),
    "eac3": (6, 48_000),
    "ac3": (6, 48_000),
    "mp3": (2, 48_000),
    "flac": (8, 192_000),
}
_LOSSLESS_AUDIO = frozenset({"flac", "alac"})

# Target video bitrates for H.264 by output height (close to common HLS
# authoring ladders); HEVC, VP9 and AV1 need less for the same quality.
_BITRATE_LADDER = (
    (240, 400_000),
    (360, 800_000),
    (480, 1_400_000),
    (720, 3_000_000),
    (1080, 6_000_000),
    (1440, 10_000_000),
    (2160, 16_000_000),
)
_CODEC_EFFICIENCY = {"h264": 1.0, "hevc": 0.6, "vp9": 0.6, "av1": 0.5}
_MIN_VIDEO_BITRATE = 200_000


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class PlaybackMode(StrEnum):
    DIRECT_PLAY = "direct_play"
    REMUX = "remux"
    DIRECT_STREAM = "direct_stream"
    TRANSCODE = "transcode"


class Delivery(StrEnum):
    FILE = "file"
    HLS = "hls"


class StreamAction(StrEnum):
    COPY = "copy"
    TRANSCODE = "transcode"


class SubtitleDelivery(StrEnum):
    EMBEDDED = "embedded"
    EXTERNAL = "external"
    BURN_IN = "burn_in"


class ReasonCode(StrEnum):
    """Why a cheaper playback mode was not possible."""

    DIRECT_PLAY_DISABLED = "direct_play_disabled"
    CONTAINER_UNSUPPORTED = "container_unsupported"
    VIDEO_CODEC_UNSUPPORTED = "video_codec_unsupported"
    VIDEO_PROFILE_UNSUPPORTED = "video_profile_unsupported"
    VIDEO_LEVEL_UNSUPPORTED = "video_level_unsupported"
    VIDEO_RESOLUTION_UNSUPPORTED = "video_resolution_unsupported"
    VIDEO_BIT_DEPTH_UNSUPPORTED = "video_bit_depth_unsupported"
    VIDEO_FRAME_RATE_UNSUPPORTED = "video_frame_rate_unsupported"
    VIDEO_DYNAMIC_RANGE_UNSUPPORTED = "video_dynamic_range_unsupported"
    VIDEO_INTERLACED_UNSUPPORTED = "video_interlaced_unsupported"
    VIDEO_CODEC_TAG_UNSUPPORTED = "video_codec_tag_unsupported"
    VIDEO_NOT_STREAMABLE = "video_not_streamable"
    VIDEO_KEYFRAMES_TOO_DENSE = "video_keyframes_too_dense"
    AUDIO_CODEC_UNSUPPORTED = "audio_codec_unsupported"
    AUDIO_CHANNELS_UNSUPPORTED = "audio_channels_unsupported"
    AUDIO_SAMPLE_RATE_UNSUPPORTED = "audio_sample_rate_unsupported"
    AUDIO_NOT_STREAMABLE = "audio_not_streamable"
    AUDIO_TRACK_SELECTION = "audio_track_selection"
    SUBTITLE_BURN_IN_REQUIRED = "subtitle_burn_in_required"
    BITRATE_LIMIT = "bitrate_limit"
    RESOLUTION_LIMIT = "resolution_limit"
    # Only in PlaybackNotPossibleError.reasons:
    NOT_PLAYABLE = "not_playable"
    HLS_UNSUPPORTED = "hls_unsupported"
    TRANSCODING_DISABLED = "transcoding_disabled"
    NO_VIDEO_ENCODER = "no_video_encoder"
    NO_AUDIO_ENCODER = "no_audio_encoder"


class Reason(_Model):
    code: ReasonCode
    stream_index: int | None = None
    message: str


class VideoPlan(_Model):
    stream_index: int
    action: StreamAction
    codec: str
    codec_tag: str | None = None
    width: int | None = None
    height: int | None = None
    bitrate: int | None = None
    frame_rate: FrameRate | None = None
    bit_depth: int | None = None
    dynamic_range: HdrFormat = Field(description="What the client will display")
    tone_map: bool = False
    deinterlace: bool = False


class AudioPlan(_Model):
    stream_index: int
    action: StreamAction
    codec: str
    channels: int | None = None
    sample_rate: int | None = None
    bitrate: int | None = None


class SubtitlePlan(_Model):
    stream_index: int
    delivery: SubtitleDelivery
    format: str = Field(description="Codec inside the file, or the format of the separate file")


class PlaybackDecision(_Model):
    mode: PlaybackMode
    delivery: Delivery
    container: str = Field(description="Original container for files, fmp4 for HLS segments")
    video: VideoPlan | None = None
    audio: AudioPlan | None = None
    audio_renditions: tuple[AudioPlan, ...] = Field(
        default=(),
        description="HLS: the file's other audio streams, offered next to ``audio`` as "
        "renditions (empty: ``audio`` is muxed into the video segments)",
    )
    subtitle: SubtitlePlan | None = None
    estimated_bitrate: int | None = None
    reasons: tuple[Reason, ...] = ()

    @property
    def reason_codes(self) -> tuple[ReasonCode, ...]:
        return tuple(reason.code for reason in self.reasons)


def decide_playback(
    analysis: MediaAnalysis,
    client: ClientCapabilities,
    request: PlaybackRequest | None = None,
    settings: TranscodeSettings | None = None,
    *,
    copy_video: bool = True,
) -> PlaybackDecision:
    """Choose how ``analysis``'s file is delivered to ``client``.

    ``copy_video=False`` when the file's keyframes are too close together to
    cut copied video into HLS pieces (more than
    :data:`~framehall.media.layout.MAX_PIECES_PER_SEGMENT` in a segment, see
    :func:`~framehall.media.layout.densest_segment`): streamed video is then
    transcoded. Direct Play is not affected.

    Raises :class:`PlaybackStreamNotFoundError` for a requested stream that
    does not exist and :class:`PlaybackNotPossibleError` (with all reasons)
    when no mode works, for example because transcoding is disabled or the
    client supports neither the file nor HLS.
    """
    request = request or PlaybackRequest()
    settings = settings or TranscodeSettings()
    if analysis.media_kind is MediaKind.SUBTITLE:
        msg = "subtitle files are not played on their own"
        reason = Reason(code=ReasonCode.NOT_PLAYABLE, message=msg)
        raise PlaybackNotPossibleError(msg, reasons=(reason,))

    video = analysis.primary_video
    audio = _select_audio(analysis, request)
    subtitle = _select_subtitle(analysis, request)
    reasons = _Reasons()
    bitrate_limit = _min_limit(client.max_bitrate, request.max_bitrate)

    video_transcode = False
    audio_transcode = False
    remux = False

    if video is not None:
        video_transcode = reasons.extend(_video_reasons(video, client))
        if request.max_height is not None and _quality_height(video) > request.max_height:
            reasons.add(
                ReasonCode.RESOLUTION_LIMIT,
                video.index,
                f"{video.width}x{video.height} exceeds the chosen quality of {request.max_height}p",
            )
            video_transcode = True
        remux = reasons.extend(_sample_entry_reasons(video, analysis.container, client))

    if audio is not None:
        audio_transcode = reasons.extend(_audio_reasons(audio, client))
        default_audio = analysis.primary_audio
        if (
            len(analysis.audio_streams) > 1
            and not client.audio_track_selection
            and default_audio is not None
            and audio.index != default_audio.index
        ):
            reasons.add(
                ReasonCode.AUDIO_TRACK_SELECTION,
                audio.index,
                "the client cannot switch audio tracks inside the file",
            )
            remux = True

    over_limit = bitrate_limit is not None and (analysis.bitrate or 0) > bitrate_limit
    if over_limit:
        reasons.add(
            ReasonCode.BITRATE_LIMIT,
            None,
            f"{analysis.bitrate} bit/s exceed the limit of {bitrate_limit} bit/s",
        )
        if video is not None:
            video_transcode = True
        else:
            audio_transcode = True

    if analysis.container not in client.containers:
        reasons.add(
            ReasonCode.CONTAINER_UNSUPPORTED,
            None,
            f"the client does not play {analysis.container} files",
        )
        remux = True
    if not request.allow_direct_play:
        reasons.add(ReasonCode.DIRECT_PLAY_DISABLED, None, "direct play was turned off")
        remux = True

    subtitle_format = _external_subtitle_format(subtitle, client) if subtitle else None
    embeddable = subtitle is not None and subtitle.codec in client.embedded_subtitle_codecs
    if subtitle is not None and subtitle_format is None and not embeddable:
        reasons.add(
            ReasonCode.SUBTITLE_BURN_IN_REQUIRED,
            subtitle.index,
            f"the client cannot show {subtitle.codec} subtitles",
        )
        video_transcode = video is not None

    streamed = video_transcode or audio_transcode or remux
    if streamed:
        # HLS cannot carry embedded subtitles that have no separate format.
        if subtitle is not None and subtitle_format is None and embeddable and video is not None:
            reasons.add(
                ReasonCode.SUBTITLE_BURN_IN_REQUIRED,
                subtitle.index,
                f"{subtitle.codec} subtitles cannot be streamed separately",
            )
            video_transcode = True
        if video is not None and not video_transcode and video.codec not in HLS_VIDEO_CODECS:
            reasons.add(
                ReasonCode.VIDEO_NOT_STREAMABLE,
                video.index,
                f"{video.codec} cannot be copied into HLS segments",
            )
            video_transcode = True
        if video is not None and not video_transcode and not copy_video:
            reasons.add(
                ReasonCode.VIDEO_KEYFRAMES_TOO_DENSE,
                video.index,
                "the keyframes are too close together to cut the video into segments unchanged",
            )
            video_transcode = True
        if audio is not None and not audio_transcode and audio.codec not in HLS_AUDIO_CODECS:
            reasons.add(
                ReasonCode.AUDIO_NOT_STREAMABLE,
                audio.index,
                f"{audio.codec} cannot be copied into HLS segments",
            )
            audio_transcode = True

    if video_transcode or (video is None and audio_transcode):
        mode = PlaybackMode.TRANSCODE
    elif audio_transcode:
        mode = PlaybackMode.DIRECT_STREAM
    elif remux:
        mode = PlaybackMode.REMUX
    else:
        mode = PlaybackMode.DIRECT_PLAY

    _check_possible(mode, client, settings, reasons)

    audio_plan = _audio_plan(audio, audio_transcode, client, settings, reasons) if audio else None
    audio_bitrate = audio_plan.bitrate if audio_plan else None
    video_plan = None
    if video is not None:
        video_plan = _video_plan(
            video,
            transcode=video_transcode,
            streamed=mode is not PlaybackMode.DIRECT_PLAY,
            analysis=analysis,
            client=client,
            request=request,
            settings=settings,
            bitrate_limit=bitrate_limit,
            audio_bitrate=audio_bitrate or 0,
            reasons=reasons,
        )
    subtitle_plan = None
    if subtitle is not None:
        subtitle_plan = _subtitle_plan(subtitle, mode, subtitle_format, embeddable)

    renditions: tuple[AudioPlan, ...] = ()
    if (
        mode is not PlaybackMode.DIRECT_PLAY
        and request.audio_renditions
        and video is not None
        and audio is not None
    ):
        renditions = _audio_renditions(analysis, audio, client, settings)
    if renditions:
        # Every rendition plays with the video: the variant's bandwidth
        # counts the largest one (RFC 8216, section 4.3.4.2).
        rates = [plan.bitrate for plan in (audio_plan, *renditions) if plan and plan.bitrate]
        audio_bitrate = max(rates, default=audio_bitrate)

    if mode in (PlaybackMode.DIRECT_PLAY, PlaybackMode.REMUX):
        estimated = analysis.bitrate
    else:
        parts = [
            video_plan.bitrate if video_plan else None,
            audio_bitrate,
        ]
        known = [part for part in parts if part is not None]
        estimated = sum(known) if known else None

    return PlaybackDecision(
        mode=mode,
        delivery=Delivery.FILE if mode is PlaybackMode.DIRECT_PLAY else Delivery.HLS,
        container=analysis.container if mode is PlaybackMode.DIRECT_PLAY else "fmp4",
        video=video_plan,
        audio=audio_plan,
        audio_renditions=renditions,
        subtitle=subtitle_plan,
        estimated_bitrate=estimated,
        reasons=reasons.items(),
    )


# --------------------------------------------------------------------------
# stream selection


def _select_audio(analysis: MediaAnalysis, request: PlaybackRequest) -> AudioStream | None:
    if request.audio_stream_index is not None:
        for stream in analysis.audio_streams:
            if stream.index == request.audio_stream_index:
                return stream
        msg = f"audio stream {request.audio_stream_index} does not exist"
        raise PlaybackStreamNotFoundError(msg)
    for language in request.audio_languages:
        matches = [stream for stream in analysis.audio_streams if stream.language == language]
        if matches:
            # Prefer the main track over commentary, then the default-flagged one.
            return min(
                matches,
                key=lambda s: (s.disposition.commentary, not s.disposition.default),
            )
    return analysis.primary_audio


def _select_subtitle(analysis: MediaAnalysis, request: PlaybackRequest) -> SubtitleStream | None:
    if request.subtitle_stream_index is None:
        return None
    for stream in analysis.subtitle_streams:
        if stream.index == request.subtitle_stream_index:
            return stream
    msg = f"subtitle stream {request.subtitle_stream_index} does not exist"
    raise PlaybackStreamNotFoundError(msg)


# --------------------------------------------------------------------------
# compatibility checks


class _Reasons:
    def __init__(self) -> None:
        self._items: list[Reason] = []

    def add(self, code: ReasonCode, stream_index: int | None, message: str) -> None:
        if any(r.code is code and r.stream_index == stream_index for r in self._items):
            return
        self._items.append(Reason(code=code, stream_index=stream_index, message=message))

    def extend(self, reasons: Iterable[Reason]) -> bool:
        added = False
        for reason in reasons:
            self.add(reason.code, reason.stream_index, reason.message)
            added = True
        return added

    def items(self) -> tuple[Reason, ...]:
        return tuple(self._items)


def _reason(code: ReasonCode, stream_index: int, message: str) -> Reason:
    return Reason(code=code, stream_index=stream_index, message=message)


def displayed_dynamic_range(video: VideoStream, support: VideoCodecSupport) -> HdrFormat | None:
    """What the client shows when it decodes ``video`` itself; ``None`` if it cannot.

    Dolby Vision falls back to its compatible base layer and HDR10+ to HDR10
    on clients without them. SDR is always displayable.
    """
    hdr = video.hdr_format
    ranges = set(support.dynamic_ranges) | {HdrFormat.SDR}
    if hdr in ranges:
        return hdr
    if hdr is HdrFormat.DOLBY_VISION and video.dolby_vision is not None:
        fallback = video.dolby_vision.compatible_format
        if fallback is not None and fallback in ranges:
            return fallback
    if hdr is HdrFormat.HDR10_PLUS and HdrFormat.HDR10 in ranges:
        return HdrFormat.HDR10
    return None


def _video_reasons(video: VideoStream, client: ClientCapabilities) -> list[Reason]:
    index = video.index
    support = client.video_support(video.codec)
    if support is None:
        message = f"the client does not decode {video.codec} video"
        return [_reason(ReasonCode.VIDEO_CODEC_UNSUPPORTED, index, message)]
    found: list[Reason] = []
    profile = (video.profile or "").lower()
    if support.profiles is not None and profile and profile not in support.profiles:
        message = f"profile {video.profile} is not supported"
        found.append(_reason(ReasonCode.VIDEO_PROFILE_UNSUPPORTED, index, message))
    if support.max_level is not None and (video.level or 0) > support.max_level:
        message = f"level {video.level} exceeds {support.max_level}"
        found.append(_reason(ReasonCode.VIDEO_LEVEL_UNSUPPORTED, index, message))
    too_wide = support.max_width is not None and (video.width or 0) > support.max_width
    too_high = support.max_height is not None and (video.height or 0) > support.max_height
    if too_wide or too_high:
        message = f"{video.width}x{video.height} exceeds the client's maximum"
        found.append(_reason(ReasonCode.VIDEO_RESOLUTION_UNSUPPORTED, index, message))
    if video.bit_depth is not None and video.bit_depth > support.max_bit_depth:
        message = f"{video.bit_depth}-bit video exceeds {support.max_bit_depth} bits"
        found.append(_reason(ReasonCode.VIDEO_BIT_DEPTH_UNSUPPORTED, index, message))
    frame_rate = video.frame_rate.value if video.frame_rate else 0.0
    if support.max_frame_rate is not None and frame_rate > support.max_frame_rate + 0.01:
        message = f"{frame_rate:.3f} fps exceeds {support.max_frame_rate:g}"
        found.append(_reason(ReasonCode.VIDEO_FRAME_RATE_UNSUPPORTED, index, message))
    if displayed_dynamic_range(video, support) is None:
        message = f"{video.hdr_format.value} needs tone mapping for this client"
        found.append(_reason(ReasonCode.VIDEO_DYNAMIC_RANGE_UNSUPPORTED, index, message))
    if video.interlaced and not support.interlaced:
        message = "interlaced video must be deinterlaced for this client"
        found.append(_reason(ReasonCode.VIDEO_INTERLACED_UNSUPPORTED, index, message))
    return found


def _sample_entry_reasons(
    video: VideoStream, container: str, client: ClientCapabilities
) -> list[Reason]:
    """MP4 sample entries such as ``hev1`` that the client rejects but a remux can fix."""
    support = client.video_support(video.codec)
    if support is None or support.codec_tags is None or video.codec_tag is None:
        return []
    if container not in _MP4_FAMILY or video.codec_tag in support.codec_tags:
        return []
    message = f"sample entry {video.codec_tag} is not accepted, needs {support.codec_tags[0]}"
    return [_reason(ReasonCode.VIDEO_CODEC_TAG_UNSUPPORTED, video.index, message)]


def _audio_reasons(audio: AudioStream, client: ClientCapabilities) -> list[Reason]:
    index = audio.index
    support = client.audio_support(audio.codec)
    if support is None:
        message = f"the client does not decode {audio.codec} audio"
        return [_reason(ReasonCode.AUDIO_CODEC_UNSUPPORTED, index, message)]
    found: list[Reason] = []
    if audio.channels is not None and audio.channels > support.max_channels:
        message = f"{audio.channels} channels exceed {support.max_channels}"
        found.append(_reason(ReasonCode.AUDIO_CHANNELS_UNSUPPORTED, index, message))
    if support.max_sample_rate is not None and (audio.sample_rate or 0) > support.max_sample_rate:
        message = f"{audio.sample_rate} Hz exceeds {support.max_sample_rate} Hz"
        found.append(_reason(ReasonCode.AUDIO_SAMPLE_RATE_UNSUPPORTED, index, message))
    return found


def _external_subtitle_format(subtitle: SubtitleStream, client: ClientCapabilities) -> str | None:
    if not subtitle.text_based:
        return None
    if subtitle.codec in ("ass", "ssa") and "ass" in client.subtitle_formats:
        return "ass"
    if "webvtt" in client.subtitle_formats:
        return "webvtt"
    return None


def _check_possible(
    mode: PlaybackMode,
    client: ClientCapabilities,
    settings: TranscodeSettings,
    reasons: _Reasons,
) -> None:
    if mode is PlaybackMode.DIRECT_PLAY:
        return
    if not client.hls:
        reasons.add(ReasonCode.HLS_UNSUPPORTED, None, "the client cannot play HLS streams")
        msg = "the file cannot be played directly and the client does not support HLS"
        raise PlaybackNotPossibleError(msg, reasons=reasons.items())
    if mode is not PlaybackMode.REMUX and not settings.allow_transcoding:
        reasons.add(ReasonCode.TRANSCODING_DISABLED, None, "transcoding is not allowed")
        msg = "the file needs transcoding, which is not allowed"
        raise PlaybackNotPossibleError(msg, reasons=reasons.items())


# --------------------------------------------------------------------------
# output plans


def _video_plan(
    video: VideoStream,
    *,
    transcode: bool,
    streamed: bool,
    analysis: MediaAnalysis,
    client: ClientCapabilities,
    request: PlaybackRequest,
    settings: TranscodeSettings,
    bitrate_limit: int | None,
    audio_bitrate: int,
    reasons: _Reasons,
) -> VideoPlan:
    if not transcode:
        support = client.video_support(video.codec)
        shown = displayed_dynamic_range(video, support) if support else None
        tag = _SAMPLE_ENTRIES.get(video.codec) if streamed else video.codec_tag
        return VideoPlan(
            stream_index=video.index,
            action=StreamAction.COPY,
            codec=video.codec,
            codec_tag=tag,
            width=video.width,
            height=video.height,
            bitrate=video.bitrate,
            frame_rate=video.frame_rate,
            bit_depth=video.bit_depth,
            dynamic_range=shown or video.hdr_format,
        )

    encoder, target = _video_encoder(client, settings, reasons)
    source_range = _transcode_source_range(video)
    keeps_hdr = (
        source_range is not HdrFormat.SDR
        and encoder in ("hevc", "av1", "vp9")
        and source_range in target.dynamic_ranges
        and target.max_bit_depth >= 10
    )
    output_range = source_range if keeps_hdr else HdrFormat.SDR

    box = _Box(target.max_width, target.max_height).limit_quality(request.max_height)
    bitrate = _ladder_bitrate(encoder, box.quality_height(video))
    if bitrate_limit is not None:
        budget = max(bitrate_limit - audio_bitrate, _MIN_VIDEO_BITRATE)
        box = box.limit_quality(_rung_for_budget(encoder, budget, box.quality_height(video)))
        bitrate = min(budget, _ladder_bitrate(encoder, box.quality_height(video)))
    if analysis.bitrate is not None:
        bitrate = max(min(bitrate, analysis.bitrate), _MIN_VIDEO_BITRATE)
    width, height = _even(*_scaled(video, box.width, box.height))

    return VideoPlan(
        stream_index=video.index,
        action=StreamAction.TRANSCODE,
        codec=encoder,
        codec_tag=_SAMPLE_ENTRIES.get(encoder),
        width=width,
        height=height,
        bitrate=bitrate,
        frame_rate=_capped_frame_rate(video.frame_rate, target.max_frame_rate),
        bit_depth=10 if keeps_hdr else 8,
        dynamic_range=output_range,
        tone_map=video.hdr_format is not HdrFormat.SDR and not keeps_hdr,
        deinterlace=bool(video.interlaced),
    )


def _video_encoder(
    client: ClientCapabilities, settings: TranscodeSettings, reasons: _Reasons
) -> tuple[str, VideoCodecSupport]:
    for encoder in settings.video_encoders:
        support = client.video_support(encoder)
        if support is not None:
            return encoder, support
    reasons.add(
        ReasonCode.NO_VIDEO_ENCODER,
        None,
        "the server cannot encode any video codec the client plays",
    )
    msg = "no video encoder matches the client"
    raise PlaybackNotPossibleError(msg, reasons=reasons.items())


def _transcode_source_range(video: VideoStream) -> HdrFormat:
    """Dynamic range a re-encode can keep: dynamic metadata (DV, HDR10+) is dropped."""
    if video.hdr_format is HdrFormat.DOLBY_VISION:
        fallback = video.dolby_vision.compatible_format if video.dolby_vision else None
        return fallback or HdrFormat.DOLBY_VISION
    if video.hdr_format is HdrFormat.HDR10_PLUS:
        return HdrFormat.HDR10
    return video.hdr_format


def _audio_plan(
    audio: AudioStream,
    transcode: bool,
    client: ClientCapabilities,
    settings: TranscodeSettings,
    reasons: _Reasons,
) -> AudioPlan:
    if not transcode:
        return AudioPlan(
            stream_index=audio.index,
            action=StreamAction.COPY,
            codec=audio.codec,
            channels=audio.channels,
            sample_rate=audio.sample_rate,
            bitrate=audio.bitrate,
        )
    encoder, support = _audio_encoder(client, settings, reasons)
    encoder_channels, encoder_rate = _AUDIO_ENCODER_LIMITS.get(encoder, (2, 48_000))
    channels = min(audio.channels or 2, support.max_channels, encoder_channels)
    sample_rate = min(
        audio.sample_rate or 48_000,
        support.max_sample_rate or encoder_rate,
        encoder_rate,
    )
    if encoder == "opus":
        sample_rate = 48_000
    return AudioPlan(
        stream_index=audio.index,
        action=StreamAction.TRANSCODE,
        codec=encoder,
        channels=channels,
        sample_rate=sample_rate,
        bitrate=audio_bitrate(encoder, channels),
    )


def _audio_renditions(
    analysis: MediaAnalysis,
    chosen: AudioStream,
    client: ClientCapabilities,
    settings: TranscodeSettings,
) -> tuple[AudioPlan, ...]:
    """Plans for the file's other audio streams, in file order, as HLS renditions.

    A stream the client plays and HLS carries is copied, any other one is
    encoded like the chosen stream would be. Streams the server cannot
    deliver are left out, and so is everything past
    :data:`MAX_AUDIO_RENDITIONS` streams in all.
    """
    plans: list[AudioPlan] = []
    for stream in analysis.audio_streams:
        if stream.index == chosen.index:
            continue
        if len(plans) + 1 >= MAX_AUDIO_RENDITIONS:
            break
        # Reasons about other streams stay out of the decision's reasons.
        scratch = _Reasons()
        transcode = scratch.extend(_audio_reasons(stream, client))
        transcode = transcode or stream.codec not in HLS_AUDIO_CODECS
        try:
            plans.append(_audio_plan(stream, transcode, client, settings, scratch))
        except PlaybackNotPossibleError:
            continue
    return tuple(plans)


def _audio_encoder(
    client: ClientCapabilities, settings: TranscodeSettings, reasons: _Reasons
) -> tuple[str, AudioCodecSupport]:
    for encoder in settings.audio_encoders:
        support = client.audio_support(encoder)
        if support is not None:
            return encoder, support
    reasons.add(
        ReasonCode.NO_AUDIO_ENCODER,
        None,
        "the server cannot encode any audio codec the client plays",
    )
    msg = "no audio encoder matches the client"
    raise PlaybackNotPossibleError(msg, reasons=reasons.items())


def audio_bitrate(codec: str, channels: int) -> int | None:
    """Target bitrate of an audio encode; ``None`` for lossless codecs."""
    if codec in _LOSSLESS_AUDIO:
        return None
    if codec in ("ac3", "eac3"):
        return 192_000 if channels <= 2 else 640_000
    if codec == "mp3":
        return 192_000 if channels > 1 else 128_000
    return min(64_000 * channels, 512_000)


def _subtitle_plan(
    subtitle: SubtitleStream,
    mode: PlaybackMode,
    external_format: str | None,
    embeddable: bool,
) -> SubtitlePlan:
    if mode is PlaybackMode.DIRECT_PLAY and embeddable:
        delivery, fmt = SubtitleDelivery.EMBEDDED, subtitle.codec
    elif external_format is not None:
        delivery, fmt = SubtitleDelivery.EXTERNAL, external_format
    else:
        delivery, fmt = SubtitleDelivery.BURN_IN, subtitle.codec
    return SubtitlePlan(stream_index=subtitle.index, delivery=delivery, format=fmt)


# --------------------------------------------------------------------------
# sizes and bitrates


def _min_limit(*values: int | None) -> int | None:
    known = [value for value in values if value is not None]
    return min(known) if known else None


def _scaled(
    video: VideoStream, max_width: int | None, max_height: int | None
) -> tuple[int | None, int | None]:
    """Fit the frame into the limits, keeping the aspect ratio, with even sizes."""
    if video.width is None or video.height is None:
        return video.width, video.height
    scale = 1.0
    if max_width is not None:
        scale = min(scale, max_width / video.width)
    if max_height is not None:
        scale = min(scale, max_height / video.height)
    if scale >= 1.0:
        return video.width, video.height
    width = max(2, round(video.width * scale / 2) * 2)
    height = max(2, round(video.height * scale / 2) * 2)
    return width, height


def _even(width: int | None, height: int | None) -> tuple[int | None, int | None]:
    """Round down to even sizes: encoders reject odd sizes with 4:2:0 chroma."""
    return (
        None if width is None else max(2, width - width % 2),
        None if height is None else max(2, height - height % 2),
    )


def _quality_width(height: int) -> int:
    """Width of a 16:9 frame with ``height`` lines, rounded to an even number."""
    return round(height * 16 / 9 / 2) * 2


def _quality_height(video: VideoStream) -> int:
    """Quality class of a frame: 1920x800 (scope) counts as 1080p, 1440x1080 too."""
    width, height = video.width or 0, video.height or 0
    return max(height, round(width * 9 / 16))


class _Box:
    """Largest output frame, as width and height limits."""

    def __init__(self, width: int | None, height: int | None) -> None:
        self.width = width
        self.height = height

    def limit_quality(self, quality: int | None) -> _Box:
        """Also fit inside a 16:9 frame of ``quality`` lines (720 → 1280x720)."""
        if quality is None:
            return self
        return _Box(
            _min_limit(self.width, _quality_width(quality)), _min_limit(self.height, quality)
        )

    def quality_height(self, video: VideoStream) -> int | None:
        width, height = _scaled(video, self.width, self.height)
        if width is None or height is None:
            return height
        return max(height, round(width * 9 / 16))


def _ladder_bitrate(codec: str, height: int | None) -> int:
    efficiency = _CODEC_EFFICIENCY.get(codec, 1.0)
    target = height or 1080
    for rung_height, bitrate in _BITRATE_LADDER:
        if target <= rung_height:
            return round(bitrate * efficiency)
    return round(_BITRATE_LADDER[-1][1] * efficiency)


def _rung_for_budget(codec: str, budget: int, height: int | None) -> int:
    """Largest ladder height not above ``height`` that the budget serves well.

    A rung qualifies when the budget reaches at least 80 % of its target
    bitrate; below that a smaller picture looks better than a starved one.
    """
    source_height = height or _BITRATE_LADDER[-1][0]
    chosen = _BITRATE_LADDER[0][0]
    for rung_height, _ in _BITRATE_LADDER:
        if rung_height > source_height:
            break
        if _ladder_bitrate(codec, rung_height) * 0.8 <= budget:
            chosen = rung_height
    return min(chosen, source_height)


def _capped_frame_rate(frame_rate: FrameRate | None, maximum: float | None) -> FrameRate | None:
    if frame_rate is None or maximum is None or frame_rate.value <= maximum + 0.01:
        return frame_rate
    capped = Fraction(maximum).limit_denominator(1001)
    return FrameRate(numerator=capped.numerator, denominator=capped.denominator)
