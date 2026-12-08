"""Run yt-dlp with every connection going through the egress proxy.

yt-dlp is used as a library. The settings here keep it to what the
security review allows (finding 2, conditions of the egress proxy review):

- ``proxy`` is the :class:`EgressProxy` URL, so every HTTP connection of
  yt-dlp is checked against the provider's URL policy and the server's
  network rules. No cookies, no file URLs, no geo bypass.
- Only the extractors named by the provider run; the generic extractor and
  plugins never load.
- Downloads use yt-dlp's own HTTP, HLS and DASH downloaders. External
  downloaders (FFmpeg, aria2c, curl, ...) are refused, also where yt-dlp
  would fall back to them on its own, because they connect without the
  proxy. FFmpeg only merges local files.
- yt-dlp may open sockets only to the proxy: its connection helper refuses
  any other address (before a DNS lookup), it uses only its built-in
  ``urllib`` and ``websockets`` request handlers, and the standard library's
  ``NO_PROXY`` exceptions do not apply, so no host can be reached directly.
- yt-dlp's messages are never logged: in debug output they can contain the
  proxy URL with its password. Messages are only classified.
- JavaScript challenges run in deno without network or file permissions;
  remote JavaScript components are never fetched.
"""

from __future__ import annotations

import base64
import contextlib
import re
import threading
from collections.abc import Callable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Protocol
from urllib.parse import unquote, urlsplit

import structlog
import yt_dlp  # type: ignore[import-untyped]
from yt_dlp import globals as ytdlp_globals
from yt_dlp.downloader import get_suitable_downloader  # type: ignore[import-untyped]
from yt_dlp.downloader.dash import DashSegmentsFD  # type: ignore[import-untyped]
from yt_dlp.downloader.external import ExternalFD  # type: ignore[import-untyped]
from yt_dlp.downloader.hls import HlsFD  # type: ignore[import-untyped]
from yt_dlp.downloader.http import HttpFD  # type: ignore[import-untyped]
from yt_dlp.networking import _urllib as ytdlp_urllib  # type: ignore[import-untyped]
from yt_dlp.networking import _websockets as ytdlp_websockets
from yt_dlp.networking._helper import (  # type: ignore[import-untyped]
    create_connection as ytdlp_create_connection,
)
from yt_dlp.utils import (  # type: ignore[import-untyped]
    DownloadCancelled,
    DownloadError,
    ExtractorError,
    GeoRestrictedError,
    YoutubeDLError,
    determine_protocol,
)
from yt_dlp.utils.networking import select_proxy  # type: ignore[import-untyped]

from framehall.sources.errors import (
    ItemUnavailableError,
    SourceError,
    UrlRejectedError,
    UrlRejection,
)
from framehall.sources.http import FetchError, FetchFailure

log = structlog.get_logger(__name__)

YOUTUBE_EXTRACTORS: Final = ("youtube", "youtube:tab", "youtube:playlist")
REQUEST_HANDLERS: Final = frozenset({"Urllib", "Websockets"})
ALLOWED_PROTOCOLS: Final = frozenset({"https", "http", "m3u8_native", "m3u8", "http_dash_segments"})
NATIVE_DOWNLOADERS: Final = (HttpFD, HlsFD, DashSegmentsFD)
DEFAULT_SOCKET_TIMEOUT: Final = 30.0

# No plugin directories: nothing on the file system can add extractors or
# post-processors.
ytdlp_globals.plugin_dirs.value = []


def _refuse_external_download(self: object, filename: object, info_dict: object) -> bool:
    raise DownloadError("External downloaders are disabled.")


# Process-wide: yt-dlp falls back to FFmpeg on its own for some HLS streams
# (HlsFD creates FFmpegFD directly), and FFmpeg would connect without the proxy.
ExternalFD.real_download = _refuse_external_download

# The proxy a running yt-dlp call may connect to, set in the calling thread.
_PROXY_ENDPOINT: ContextVar[tuple[str, int] | None] = ContextVar(
    "framehall_ytdlp_proxy", default=None
)


def _proxy_only_connection(address: tuple[str, int], *args: Any, **kwargs: Any) -> Any:
    """yt-dlp's socket helper, limited to the egress proxy of the current call."""
    allowed = _PROXY_ENDPOINT.get()
    if allowed is None or (str(address[0]), int(address[1])) != allowed:
        raise OSError("connections outside the egress proxy are refused")
    return ytdlp_create_connection(address, *args, **kwargs)


ytdlp_urllib.create_connection = _proxy_only_connection
ytdlp_websockets.create_connection = _proxy_only_connection


def _proxy_open_without_bypass(self: Any, request: Any) -> None:
    """Send every request to the proxy, also for hosts listed in ``NO_PROXY``.

    The standard library skips the proxy for names in the environment's
    ``NO_PROXY`` (``localhost``, internal names); here nothing is skipped.
    """
    proxy = select_proxy(request.get_full_url(), self.proxies)
    if proxy is None:
        return
    parts = urlsplit(proxy)
    if parts.scheme != "http" or not parts.hostname:
        raise OSError("only the HTTP egress proxy is supported")
    if parts.username is not None:
        credentials = f"{unquote(parts.username)}:{unquote(parts.password or '')}"
        encoded = base64.b64encode(credentials.encode()).decode("ascii")
        request.add_header("Proxy-authorization", f"Basic {encoded}")
    request.set_proxy(parts.netloc.rpartition("@")[2], "http")


ytdlp_urllib.ProxyHandler.proxy_open = _proxy_open_without_bypass


class ProgressCallback(Protocol):
    def __call__(self, written: int, total: int | None) -> None: ...


@dataclass(frozen=True, slots=True)
class RunnerSettings:
    js_runtime: Path | None = None
    """deno executable; ``None`` lets yt-dlp look for ``deno`` on ``PATH``."""
    ffmpeg: Path | None = None
    """FFmpeg for merging local video and audio files; ``None`` searches ``PATH``."""
    cache_directory: Path | None = None
    socket_timeout: float = DEFAULT_SOCKET_TIMEOUT
    extractors: tuple[str, ...] = YOUTUBE_EXTRACTORS
    extra_extractors: tuple[type, ...] = field(default=())
    """Additional extractor classes (tests use fixture extractors)."""


class _Messages:
    """yt-dlp's logger: keeps classified messages, never logs their text."""

    def __init__(self) -> None:
        self.texts: list[str] = []
        self.warnings = 0

    def debug(self, message: str) -> None:
        self._keep(message)

    def info(self, message: str) -> None:
        self._keep(message)

    def warning(self, message: str) -> None:
        self.warnings += 1
        self._keep(message)

    def error(self, message: str) -> None:
        self._keep(message)

    def _keep(self, message: object) -> None:
        if isinstance(message, str) and len(self.texts) < 200:
            self.texts.append(message[:500])

    def mention(self, *needles: str) -> bool:
        return any(needle in text for text in self.texts for needle in needles)


class _GuardedYoutubeDL(yt_dlp.YoutubeDL):  # type: ignore[misc]
    """Refuses every download method except yt-dlp's own HTTP, HLS and DASH code,
    and every request handler except the built-in ``urllib`` and ``websockets``."""

    def build_request_director(self, handlers: Any, preferences: Any = None) -> Any:
        allowed = [handler for handler in handlers if handler.RH_KEY in REQUEST_HANDLERS]
        return super().build_request_director(allowed, preferences)

    def dl(
        self, name: str, info: dict[str, Any], subtitle: bool = False, test: bool = False
    ) -> Any:
        protocols = str(info.get("protocol") or determine_protocol(info)).split("+")
        if not all(protocol in ALLOWED_PROTOCOLS for protocol in protocols):
            raise DownloadError("Download protocol not allowed.")
        downloader = get_suitable_downloader(info, self.params, to_stdout=(name == "-"))
        if downloader not in NATIVE_DOWNLOADERS:
            raise DownloadError("Download method not allowed.")
        return super().dl(name, info, subtitle=subtitle, test=test)


@dataclass(slots=True)
class DownloadResult:
    path: Path
    size_bytes: int


_UNAVAILABLE_MESSAGES: Final = (
    (("Private video",), "private"),
    (("members-only", "Join this channel", "available to this channel's members"), "members_only"),
    (("confirm your age", "age-restricted", "inappropriate for some users"), "age_restricted"),
    (("not a bot", "Sign in to confirm"), "sign_in_required"),
    (("Premieres in", "live event will begin", "This live event"), "not_yet_available"),
    (
        (
            "Video unavailable",
            "has been removed",
            "account associated with this video has been terminated",
            "This video is no longer available",
            "does not exist",
            "The playlist does not exist",
            "This channel does not exist",
        ),
        "removed",
    ),
    (("Unsupported URL", "No suitable extractor"), "unsupported"),
)


class YtDlpRunner:
    """One yt-dlp configuration bound to one egress proxy. Blocking calls.

    ``refusal`` returns the egress proxy's latest refusal reason, so that a
    connection the proxy refused is reported as a URL rejection.
    """

    def __init__(
        self,
        proxy_url: str,
        settings: RunnerSettings,
        *,
        refusal: Callable[[], str | None] = lambda: None,
    ) -> None:
        self._proxy_url = proxy_url
        self._settings = settings
        self._refusal = refusal
        parts = urlsplit(proxy_url)
        if parts.hostname is None or parts.port is None:
            msg = "the proxy URL needs a host and a port"
            raise ValueError(msg)
        self._endpoint = (parts.hostname, parts.port)

    @contextlib.contextmanager
    def _only_through_proxy(self) -> Any:
        token = _PROXY_ENDPOINT.set(self._endpoint)
        try:
            yield
        finally:
            _PROXY_ENDPOINT.reset(token)

    def _params(self, messages: _Messages) -> dict[str, Any]:
        settings = self._settings
        runtime: dict[str, Any] = {"path": str(settings.js_runtime)} if settings.js_runtime else {}
        return {
            "proxy": self._proxy_url,
            "allowed_extractors": [re.escape(name) for name in settings.extractors],
            "logger": messages,
            "quiet": True,
            "verbose": False,
            "no_warnings": False,
            "noprogress": True,
            "color": "no_color",
            "consoletitle": False,
            "socket_timeout": settings.socket_timeout,
            "cachedir": str(settings.cache_directory) if settings.cache_directory else False,
            "noplaylist": True,
            "ignoreerrors": False,
            "geo_bypass": False,
            "enable_file_urls": False,
            "allow_unplayable_formats": False,
            "check_formats": False,
            "cookiefile": None,
            "cookiesfrombrowser": None,
            "external_downloader": {"default": "native"},
            "hls_prefer_native": True,
            "js_runtimes": {"deno": runtime},
            "remote_components": set(),
            "writesubtitles": False,
            "writeautomaticsub": False,
            "writethumbnail": False,
            "writeinfojson": False,
            "updatetime": False,
            "lazy_playlist": False,
            "ffmpeg_location": str(settings.ffmpeg) if settings.ffmpeg else None,
        }

    def _youtube_dl(self, params: dict[str, Any]) -> _GuardedYoutubeDL:
        ydl = _GuardedYoutubeDL(params, auto_init=True)
        for extractor in self._settings.extra_extractors:
            ydl.add_info_extractor(extractor())
        return ydl

    # Extraction

    def extract(self, url: str, *, items: tuple[int, int] | None = None) -> dict[str, Any]:
        """Info for ``url``; with ``items`` a flat listing of those positions (1-based)."""
        messages = _Messages()
        params = self._params(messages)
        if items is not None:
            params |= {"extract_flat": "in_playlist", "playlist_items": f"{items[0]}-{items[1]}"}
        try:
            with self._only_through_proxy(), self._youtube_dl(params) as ydl:
                info = ydl.extract_info(url, download=False, process=items is not None)
        except YoutubeDLError as error:
            raise self._translate(error, messages) from None
        if not isinstance(info, dict):
            raise FetchError(FetchFailure.PROTOCOL)
        return dict(ydl.sanitize_info(info))

    # Download

    def download(
        self,
        url: str,
        *,
        directory: Path,
        stem: str,
        format_spec: str,
        max_bytes: int,
        progress: ProgressCallback | None = None,
        cancel: threading.Event | None = None,
    ) -> DownloadResult:
        messages = _Messages()
        sizes: dict[str, int] = {}
        too_large = False

        def hook(status: dict[str, Any]) -> None:
            nonlocal too_large
            if cancel is not None and cancel.is_set():
                raise DownloadCancelled("cancelled")
            name = str(status.get("tmpfilename") or status.get("filename") or "")
            downloaded = status.get("downloaded_bytes")
            if isinstance(downloaded, int) and downloaded >= 0:
                sizes[name] = downloaded
            written = sum(sizes.values())
            if written > max_bytes:
                too_large = True
                raise DownloadCancelled("size limit")
            if progress is not None:
                total = status.get("total_bytes") or status.get("total_bytes_estimate")
                progress(written, int(total) if isinstance(total, int | float) else None)

        params = self._params(messages) | {
            "format": format_spec,
            "paths": {"home": str(directory), "temp": str(directory)},
            "outtmpl": {"default": stem.replace("%", "%%") + ".%(ext)s"},
            "overwrites": False,
            "continuedl": True,
            "max_filesize": max_bytes,
            "progress_hooks": [hook],
            "concurrent_fragment_downloads": 1,
            "merge_output_format": "mkv/mp4",
        }
        try:
            with self._only_through_proxy(), self._youtube_dl(params) as ydl:
                info = ydl.extract_info(url, download=True)
        except DownloadCancelled:
            if too_large:
                raise FetchError(FetchFailure.TOO_LARGE) from None
            raise
        except YoutubeDLError as error:
            if too_large:
                raise FetchError(FetchFailure.TOO_LARGE) from None
            raise self._translate(error, messages) from None
        path = _downloaded_path(info, directory)
        if path is None:
            if messages.mention("max-filesize"):
                raise FetchError(FetchFailure.TOO_LARGE)
            raise FetchError(FetchFailure.PROTOCOL)
        return DownloadResult(path=path, size_bytes=path.stat().st_size)

    # Errors

    def _translate(self, error: YoutubeDLError, messages: _Messages) -> SourceError:
        cause = error
        exc_info = getattr(error, "exc_info", None)
        if isinstance(exc_info, tuple) and len(exc_info) > 1 and isinstance(exc_info[1], Exception):
            cause = exc_info[1]
        refusal = self._refusal()
        if refusal is not None:
            with contextlib.suppress(ValueError):
                return UrlRejectedError(UrlRejection(refusal))
            return FetchError(FetchFailure.CONNECTION)
        if isinstance(cause, GeoRestrictedError):
            return ItemUnavailableError("geo_blocked")
        texts = [str(error), str(cause), *messages.texts]
        for needles, reason in _UNAVAILABLE_MESSAGES:
            if any(needle in text for needle in needles for text in texts):
                return ItemUnavailableError(reason)
        if any("timed out" in text for text in texts):
            return FetchError(FetchFailure.TIMEOUT)
        if isinstance(cause, ExtractorError) and not getattr(cause, "expected", False):
            log.warning("source_ytdlp_extractor_failed", error=type(cause).__name__)
            return FetchError(FetchFailure.PROTOCOL)
        return FetchError(FetchFailure.CONNECTION)


def _downloaded_path(info: object, directory: Path) -> Path | None:
    """The finished file, which must be a regular file directly in ``directory``."""
    if not isinstance(info, dict):
        return None
    downloads = info.get("requested_downloads")
    candidates: Sequence[object] = downloads if isinstance(downloads, list) else []
    root = directory.resolve()
    for entry in candidates:
        raw = entry.get("filepath") if isinstance(entry, dict) else None
        if not isinstance(raw, str):
            continue
        path = Path(raw)
        if path.parent.resolve() != root or path.is_symlink() or not path.is_file():
            continue
        return path
    return None
