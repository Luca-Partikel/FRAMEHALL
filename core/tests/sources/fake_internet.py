"""Local stand-ins for the internet, reached only through an injected connector.

The egress proxy connects through ``Internet.connect``, which records every
address it was asked for and maps checked public addresses to local test
servers. Nothing leaves the machine.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping

type Handler = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]


async def echo(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await reader.read(1024):
        writer.write(data)
        await writer.drain()
    writer.close()


async def http_upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Answers one request with the request head and body it received."""
    head = await reader.readuntil(b"\r\n\r\n")
    length = 0
    for line in head.decode("ascii").split("\r\n"):
        if line.lower().startswith("content-length:"):
            length = int(line.split(":", 1)[1])
    body = await reader.readexactly(length) if length else b""
    payload = head + body
    writer.write(
        b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nConnection: close\r\n"
        + f"Content-Length: {len(payload)}\r\n\r\n".encode("ascii")
        + payload
    )
    await writer.drain()
    writer.close()


class Internet:
    """Upstream servers by (address, port); records every connection attempt."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []
        self.routes: dict[tuple[str, int], tuple[str, int]] = {}
        self.delay = 0.0
        self._servers: list[asyncio.Server] = []

    async def serve(self, address: str, port: int, handler: Handler) -> None:
        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        self._servers.append(server)
        self.routes[(address, port)] = ("127.0.0.1", server.sockets[0].getsockname()[1])

    async def connect(
        self, host: str, port: int
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        self.calls.append((host, port))
        if self.delay:
            await asyncio.sleep(self.delay)
        target = self.routes.get((host, port))
        if target is None:
            raise ConnectionRefusedError
        return await asyncio.open_connection(*target)

    async def close(self) -> None:
        for server in self._servers:
            server.close()
            await server.wait_closed()


def http_files(files: Mapping[str, tuple[str, bytes]]) -> Handler:
    """A one-request HTTP server for ``{path: (content type, body)}``; 404 otherwise."""

    async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        request_line = head.split(b"\r\n", 1)[0].decode("ascii")
        method, target, _ = request_line.split(" ", 2)
        found = files.get(target)
        if found is None:
            writer.write(
                b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
            )
        else:
            content_type, body = found
            writer.write(
                f"HTTP/1.1 200 OK\r\nContent-Type: {content_type}\r\n"
                f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode("ascii")
            )
            if method != "HEAD":
                writer.write(body)
        await writer.drain()
        writer.close()

    return handler
