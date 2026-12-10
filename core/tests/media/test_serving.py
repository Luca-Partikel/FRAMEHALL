"""Responses for stream URLs: conditional and partial file requests, headers."""

from __future__ import annotations

import itertools
from pathlib import Path

import anyio
import httpx
import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route
from starlette.types import Message

from framehall.media import (
    AnswerWatch,
    CacheMode,
    FileReply,
    JoinedFilesResponse,
    MediaFileResponse,
    MediaRoot,
    OpenMediaFile,
    Part,
    media_content_type,
    media_read_limiter,
    open_media_file,
    open_piece,
    plan_file_reply,
    stream_headers,
)

SIZE = 10_000
ETAG = '"2710-17f"'
DATE = "Tue, 08 Dec 2026 05:00:00 GMT"


def reply(
    method: str = "GET",
    *,
    range_header: str | None = None,
    if_range: str | None = None,
    if_none_match: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> FileReply:
    return plan_file_reply(
        method=method,
        size=SIZE,
        etag=ETAG,
        last_modified=DATE,
        content_type="video/x-matroska",
        range_header=range_header,
        if_range=if_range,
        if_none_match=if_none_match,
        extra_headers=extra_headers,
    )


def test_whole_file() -> None:
    answer = reply()
    assert answer.status == 200
    assert answer.body is not None
    assert (answer.body.start, answer.body.end) == (0, SIZE - 1)
    assert answer.headers["content-length"] == str(SIZE)
    assert answer.headers["accept-ranges"] == "bytes"
    assert answer.headers["etag"] == ETAG
    assert answer.headers["last-modified"] == DATE
    assert answer.headers["content-type"] == "video/x-matroska"


def test_stream_headers_on_every_answer() -> None:
    for answer in (
        reply(),
        reply(range_header="bytes=0-9"),
        reply(range_header="bytes=20000-"),
        reply(if_none_match=ETAG),
        reply("HEAD"),
    ):
        assert answer.headers["referrer-policy"] == "no-referrer"
        assert answer.headers["x-content-type-options"] == "nosniff"
        assert answer.headers["cache-control"] == "private"


def test_partial_content() -> None:
    answer = reply(range_header="bytes=100-199")
    assert answer.status == 206
    assert answer.body is not None
    assert (answer.body.start, answer.body.end) == (100, 199)
    assert answer.headers["content-range"] == f"bytes 100-199/{SIZE}"
    assert answer.headers["content-length"] == "100"


def test_range_after_the_end() -> None:
    answer = reply(range_header="bytes=20000-")
    assert answer.status == 416
    assert answer.body is None
    assert answer.headers["content-range"] == f"bytes */{SIZE}"
    assert answer.headers["content-length"] == "0"


@pytest.mark.parametrize("if_range", [ETAG, DATE])
def test_if_range_matching(if_range: str) -> None:
    assert reply(range_header="bytes=0-9", if_range=if_range).status == 206


@pytest.mark.parametrize("if_range", ['"other"', f"W/{ETAG}", "Mon, 07 Dec 2026 05:00:00 GMT"])
def test_if_range_changed_file_gets_everything(if_range: str) -> None:
    answer = reply(range_header="bytes=0-9", if_range=if_range)
    assert answer.status == 200
    assert answer.headers["content-length"] == str(SIZE)


@pytest.mark.parametrize("header", ["bytes=0-1,5-9", "bytes=abc", "pages=0-1"])
def test_ignored_ranges_send_everything(header: str) -> None:
    assert reply(range_header=header).status == 200


@pytest.mark.parametrize("if_none_match", [ETAG, f"W/{ETAG}", '"a", ' + ETAG, "*"])
def test_not_modified(if_none_match: str) -> None:
    answer = reply(if_none_match=if_none_match, range_header="bytes=0-9")
    assert answer.status == 304
    assert answer.body is None
    assert "content-type" not in answer.headers
    assert "content-length" not in answer.headers
    assert answer.headers["etag"] == ETAG


def test_none_match_other_tag() -> None:
    assert reply(if_none_match='"other"').status == 200


def test_head_describes_the_whole_file_without_body() -> None:
    answer = reply("HEAD", range_header="bytes=0-9")
    assert answer.status == 200
    assert answer.body is None
    assert answer.headers["content-length"] == str(SIZE)


def test_empty_file() -> None:
    answer = plan_file_reply(
        method="GET", size=0, etag='"0-1"', last_modified=DATE, content_type="video/mp4"
    )
    assert (answer.status, answer.body, answer.headers["content-length"]) == (200, None, "0")


def test_extra_headers() -> None:
    disposition = 'attachment; filename="Film.mkv"'
    answer = reply(extra_headers={"Content-Disposition": disposition})
    assert answer.headers["content-disposition"] == disposition
    assert (
        "content-disposition"
        not in reply(if_none_match=ETAG, extra_headers={"Content-Disposition": disposition}).headers
    )


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "OPTIONS"])
def test_other_methods_are_refused(method: str) -> None:
    with pytest.raises(ValueError, match="GET and HEAD"):
        reply(method)


@pytest.mark.parametrize(
    ("name", "content_type"),
    [
        ("Film.MKV", "video/x-matroska"),
        ("film.mp4", "video/mp4"),
        ("track.m4a", "audio/mp4"),
        ("master.m3u8", "application/vnd.apple.mpegurl"),
        ("segment_00001.m4s", "video/mp4"),
        ("subs.vtt", "text/vtt; charset=utf-8"),
        ("page.html", "application/octet-stream"),
        ("script.js", "application/octet-stream"),
        ("image.svg", "application/octet-stream"),
        ("noextension", "application/octet-stream"),
    ],
)
def test_content_types_are_never_renderable(name: str, content_type: str) -> None:
    assert media_content_type(name) == content_type


def test_playlist_headers() -> None:
    headers = stream_headers("application/vnd.apple.mpegurl", cache=CacheMode.NO_STORE)
    assert headers["cache-control"] == "private, no-store"


# --------------------------------------------------------------------------
# MediaFileResponse


FILE_CONTENT = bytes(range(256)) * 4000  # 1,024,000 bytes, several chunks


@pytest.fixture
def media_file(tmp_path: Path) -> Path:
    root = tmp_path.resolve() / "library"
    root.mkdir()
    path = root / "film.mkv"
    path.write_bytes(FILE_CONTENT)
    return path


def _app(path: Path, opened: list[OpenMediaFile]) -> Starlette:
    async def serve(request: Request) -> Response:
        file = open_media_file(path, [MediaRoot.pin(path.parent)])
        opened.append(file)
        answer = plan_file_reply(
            method=request.method,
            size=file.size,
            etag=file.etag,
            last_modified=file.last_modified,
            content_type=media_content_type(path),
            range_header=request.headers.get("range"),
            if_range=request.headers.get("if-range"),
            if_none_match=request.headers.get("if-none-match"),
        )
        return MediaFileResponse(file, answer, chunk_size=64 * 1024)

    return Starlette(routes=[Route("/file", serve, methods=["GET", "HEAD"])])


async def test_response_sends_the_file_and_closes_it(media_file: Path) -> None:
    opened: list[OpenMediaFile] = []
    transport = httpx.ASGITransport(app=_app(media_file, opened))
    content = FILE_CONTENT
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        whole = await client.get("/file")
        assert whole.status_code == 200
        assert whole.content == content
        assert whole.headers["content-type"] == "video/x-matroska"

        part = await client.get("/file", headers={"Range": "bytes=70000-200000"})
        assert part.status_code == 206
        assert part.content == content[70000:200001]

        tail = await client.get("/file", headers={"Range": "bytes=-10"})
        assert tail.content == content[-10:]

        head = await client.head("/file")
        assert head.status_code == 200
        assert head.content == b""
        assert head.headers["content-length"] == str(len(content))

        unchanged = await client.get("/file", headers={"If-None-Match": whole.headers["etag"]})
        assert unchanged.status_code == 304

        beyond = await client.get("/file", headers={"Range": f"bytes={len(content)}-"})
        assert beyond.status_code == 416
    assert len(opened) == 6
    assert all(file.closed for file in opened)


async def test_disconnect_closes_the_file(media_file: Path) -> None:
    file = open_media_file(media_file, [MediaRoot.pin(media_file.parent)])
    answer = plan_file_reply(
        method="GET",
        size=file.size,
        etag=file.etag,
        last_modified=file.last_modified,
        content_type="video/x-matroska",
    )
    response = MediaFileResponse(file, answer, chunk_size=4096)
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        sent.append(message)

    scope = {"type": "http", "asgi": {"spec_version": "2.3"}, "method": "GET"}
    await response(scope, receive, send)
    assert file.closed
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    assert len(body) < file.size


async def test_discard_closes_an_unsent_response(media_file: Path) -> None:
    file = open_media_file(media_file, [MediaRoot.pin(media_file.parent)])
    answer = plan_file_reply(
        method="GET", size=file.size, etag=file.etag, last_modified=DATE, content_type="video/mp4"
    )
    response = MediaFileResponse(file, answer)
    await response.discard()
    await response.discard()
    assert file.closed


async def test_shrunken_file_stops_early(media_file: Path) -> None:
    file = open_media_file(media_file, [MediaRoot.pin(media_file.parent)])
    answer = plan_file_reply(
        method="GET", size=file.size, etag=file.etag, last_modified=DATE, content_type="video/mp4"
    )
    with media_file.open("r+b") as handle:
        handle.truncate(1000)
    response = MediaFileResponse(file, answer, chunk_size=300)
    chunks = [chunk async for chunk in response.body_iterator]
    assert sum(len(chunk) for chunk in chunks) == 1000
    await response.discard()
    assert file.closed


class _StalledClient:
    """A client that reads ``chunks`` body chunks and then stops reading (flow control):
    the next send never returns. It never disconnects."""

    def __init__(self, chunks: int) -> None:
        self.sent: list[Message] = []
        self.stalled = anyio.Event()
        self._chunks = chunks

    async def receive(self) -> Message:
        await anyio.sleep_forever()
        raise AssertionError  # pragma: no cover

    async def send(self, message: Message) -> None:
        if message["type"] == "http.response.body":
            if self._chunks == 0:
                self.stalled.set()
                await anyio.sleep_forever()
            self._chunks -= 1
        self.sent.append(message)

    def body(self) -> bytes:
        return b"".join(m.get("body", b"") for m in self.sent if m["type"] == "http.response.body")

    def finished(self) -> bool:
        return any(
            m["type"] == "http.response.body" and not m.get("more_body", False) for m in self.sent
        )


def _watched_response(
    kind: str, media_file: Path, tmp_path: Path, watch: AnswerWatch, closed: list[str]
) -> tuple[MediaFileResponse | JoinedFilesResponse, list[OpenMediaFile]]:
    if kind == "file":
        file = open_media_file(media_file, [MediaRoot.pin(media_file.parent)])
        answer = plan_file_reply(
            method="GET",
            size=file.size,
            etag=file.etag,
            last_modified=DATE,
            content_type="video/mp4",
        )
        response: MediaFileResponse | JoinedFilesResponse = MediaFileResponse(
            file, answer, chunk_size=1024, on_close=lambda: closed.append("closed"), watch=watch
        )
        return response, [file]
    files = [open_piece(path) for path in _pieces(tmp_path)]
    response = JoinedFilesResponse(
        files,
        method="GET",
        content_type="video/mp4",
        chunk_size=1024,
        on_close=lambda: closed.append("closed"),
        watch=watch,
    )
    return response, files


@pytest.mark.parametrize("kind", ["file", "joined"])
async def test_an_answer_its_client_stopped_reading_can_be_ended(
    kind: str, media_file: Path, tmp_path: Path
) -> None:
    watch = AnswerWatch()
    closed: list[str] = []
    response, files = _watched_response(kind, media_file, tmp_path, watch, closed)
    client = _StalledClient(chunks=2)
    scope = {"type": "http", "asgi": {"spec_version": "2.3"}, "method": "GET"}
    started = watch.moved_at
    with anyio.fail_after(5):
        async with anyio.create_task_group() as group:
            group.start_soon(response, scope, client.receive, client.send)
            await client.stalled.wait()
            assert watch.moved_at > started  # every chunk that went out moved it
            assert not watch.ended
            moved = watch.moved_at
            await anyio.sleep(0.1)
            assert watch.moved_at == moved  # a stalled send does not
            watch.end()
    # The answer stopped where it was: short of its length, the files closed.
    assert client.sent[0]["type"] == "http.response.start"
    assert len(client.body()) == 2 * 1024
    assert not client.finished()
    assert all(file.closed for file in files)
    assert closed == ["closed"]
    assert watch.ended
    watch.end()  # idempotent, nothing left to stop


async def test_an_answer_ended_before_it_starts_sends_no_body(media_file: Path) -> None:
    watch = AnswerWatch()
    watch.end()
    closed: list[str] = []
    response, files = _watched_response("file", media_file, media_file.parent, watch, closed)
    client = _StalledClient(chunks=10**6)
    scope = {"type": "http", "asgi": {"spec_version": "2.3"}, "method": "GET"}
    with anyio.fail_after(5):
        await response(scope, client.receive, client.send)
    assert [message["type"] for message in client.sent] == ["http.response.start"]
    assert files[0].closed
    assert closed == ["closed"]


async def test_a_watched_answer_that_runs_to_the_end_is_complete(media_file: Path) -> None:
    watch = AnswerWatch()
    closed: list[str] = []
    response, files = _watched_response("file", media_file, media_file.parent, watch, closed)
    client = _StalledClient(chunks=10**6)
    seen: list[float] = []

    async def send(message: Message) -> None:
        if message["type"] == "http.response.body":
            seen.append(watch.moved_at)
        await client.send(message)

    scope = {"type": "http", "asgi": {"spec_version": "2.3"}, "method": "GET"}
    with anyio.fail_after(5):
        await response(scope, client.receive, send)
    assert client.body() == FILE_CONTENT
    # Each body message goes out after the previous one moved the watch.
    assert len(seen) == len(FILE_CONTENT) // 1024 + 1
    assert all(earlier < later for earlier, later in itertools.pairwise(seen))
    assert client.finished()
    assert files[0].closed
    assert closed == ["closed"]
    watch.end()  # after the answer: nothing to stop


def test_chunk_size_must_be_positive(media_file: Path) -> None:
    with open_media_file(media_file, [MediaRoot.pin(media_file.parent)]) as file:
        answer = reply()
        with pytest.raises(ValueError, match="positive"):
            MediaFileResponse(file, answer, chunk_size=0)


async def test_reads_run_under_the_media_limiter(media_file: Path) -> None:
    assert media_read_limiter() is media_read_limiter()
    assert media_read_limiter().total_tokens == 16
    limiter = anyio.CapacityLimiter(1)
    file = open_media_file(media_file, [MediaRoot.pin(media_file.parent)])
    answer = plan_file_reply(
        method="GET", size=file.size, etag=file.etag, last_modified=DATE, content_type="video/mp4"
    )
    response = MediaFileResponse(file, answer, chunk_size=4096, limiter=limiter)
    chunks = aiter(response.body_iterator)
    # While another read holds the only thread, the response waits.
    other_read = object()
    await limiter.acquire_on_behalf_of(other_read)
    received: list[object] = []

    async def read_one() -> None:
        received.append(await anext(chunks))

    async with anyio.create_task_group() as group:
        group.start_soon(read_one)
        await anyio.sleep(0.2)
        assert received == []
        assert limiter.statistics().tasks_waiting == 1
        limiter.release_on_behalf_of(other_read)
    assert received == [FILE_CONTENT[:4096]]
    await response.discard()
    assert file.closed


def _pieces(tmp_path: Path) -> list[Path]:
    sizes = (70_000, 0, 1, 200_000)
    paths = []
    for number, size in enumerate(sizes):
        path = tmp_path / f"gop_{number:06d}.m4s"
        path.write_bytes(bytes([number + 1]) * size)
        paths.append(path)
    return paths


async def test_joined_files_are_sent_in_order_and_closed(tmp_path: Path) -> None:
    paths = _pieces(tmp_path)
    opened: list[OpenMediaFile] = []

    async def serve(request: Request) -> Response:
        files = [open_piece(path) for path in paths]
        opened.extend(files)
        return JoinedFilesResponse(
            files, method=request.method, content_type="video/mp4", chunk_size=64 * 1024
        )

    app = Starlette(routes=[Route("/segment", serve, methods=["GET", "HEAD"])])
    transport = httpx.ASGITransport(app=app)
    expected = b"".join(path.read_bytes() for path in paths)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        whole = await client.get("/segment", headers={"Range": "bytes=0-10"})
        assert whole.status_code == 200  # ranges are not offered for segments
        assert whole.content == expected
        assert whole.headers["content-length"] == str(len(expected))
        assert whole.headers["content-type"] == "video/mp4"
        assert whole.headers["referrer-policy"] == "no-referrer"
        assert whole.headers["cache-control"] == "private"
        head = await client.head("/segment")
        assert head.content == b""
        assert head.headers["content-length"] == str(len(expected))
    assert len(opened) == 8
    assert all(file.closed for file in opened)


async def test_joined_files_disconnect_and_discard_close_every_file(tmp_path: Path) -> None:
    files = [open_piece(path) for path in _pieces(tmp_path)]
    response = JoinedFilesResponse(files, method="GET", content_type="video/mp4", chunk_size=4096)

    async def receive() -> Message:
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        pass

    await response(
        {"type": "http", "asgi": {"spec_version": "2.3"}, "method": "GET"}, receive, send
    )
    assert all(file.closed for file in files)

    files = [open_piece(path) for path in _pieces(tmp_path)]
    unsent = JoinedFilesResponse(files, method="GET", content_type="video/mp4")
    await unsent.discard()
    await unsent.discard()
    assert all(file.closed for file in files)


async def test_joined_files_stop_at_a_shrunken_piece(tmp_path: Path) -> None:
    paths = _pieces(tmp_path)
    files = [open_piece(path) for path in paths]
    with paths[0].open("r+b") as handle:
        handle.truncate(1000)
    response = JoinedFilesResponse(files, method="GET", content_type="video/mp4", chunk_size=300)
    chunks = [chunk async for chunk in response.body_iterator]
    body = b"".join(chunk for chunk in chunks if isinstance(chunk, bytes))
    assert len(chunks) == 4
    assert body == b"\x01" * 1000
    await response.discard()


async def test_joined_files_send_only_the_given_parts(tmp_path: Path) -> None:
    """One track of pieces (audio renditions): new boxes as bytes, samples as ranges."""
    paths = _pieces(tmp_path)
    files = [open_piece(path) for path in paths]
    parts = [
        (Part(data=b"head"), Part(offset=10, length=5), Part(offset=69_990, length=10)),
        (Part(data=b""),),
        (),
        (Part(offset=0, length=0), Part(offset=199_999, length=1), Part(data=b"tail")),
    ]
    response = JoinedFilesResponse(
        files, method="GET", content_type="video/mp4", parts=parts, chunk_size=4
    )
    expected = b"head" + b"\x01" * 15 + b"\x04" + b"tail"
    assert response.headers["content-length"] == str(len(expected))
    chunks = [chunk async for chunk in response.body_iterator]
    assert b"".join(chunk for chunk in chunks if isinstance(chunk, bytes)) == expected
    await response.discard()
    assert all(file.closed for file in files)

    # A part beyond its file, or parts that do not match the files, are refused.
    files = [open_piece(path) for path in paths]
    with pytest.raises(ValueError, match="outside its file"):
        JoinedFilesResponse(
            files, method="GET", content_type="video/mp4",
            parts=[(Part(offset=69_999, length=2),), (), (), ()],
        )  # fmt: skip
    with pytest.raises(ValueError, match="outside its file"):
        JoinedFilesResponse(
            files, method="GET", content_type="video/mp4",
            parts=[(Part(offset=-1, length=1),), (), (), ()],
        )  # fmt: skip
    with pytest.raises(ValueError, match="every file"):
        JoinedFilesResponse(files, method="GET", content_type="video/mp4", parts=[()])
    for file in files:
        file.close()

    # A piece that shrank after it was opened ends the body early.
    files = [open_piece(path) for path in paths]
    with paths[3].open("r+b") as handle:
        handle.truncate(100)
    response = JoinedFilesResponse(
        files,
        method="GET",
        content_type="video/mp4",
        parts=[(), (), (), (Part(offset=50, length=100), Part(data=b"tail"))],
    )
    chunks = [chunk async for chunk in response.body_iterator]
    assert b"".join(chunk for chunk in chunks if isinstance(chunk, bytes)) == b"\x04" * 50
    await response.discard()


def test_joined_files_refuse_other_methods(tmp_path: Path) -> None:
    files = [open_piece(path) for path in _pieces(tmp_path)]
    with pytest.raises(ValueError, match="POST"):
        JoinedFilesResponse(files, method="POST", content_type="video/mp4")
    with pytest.raises(ValueError, match="positive"):
        JoinedFilesResponse(files, method="GET", content_type="video/mp4", chunk_size=0)
    for file in files:
        file.close()
