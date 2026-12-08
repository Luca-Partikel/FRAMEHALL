"""Fixtures for Source Manager tests. No network access: DNS is faked."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import pytest


class FakeResolver:
    """Answers DNS lookups from a fixed table and records every query."""

    def __init__(self, answers: Mapping[str, Sequence[str]] | None = None) -> None:
        self.answers: dict[str, list[str]] = {
            host: list(addresses) for host, addresses in (answers or {}).items()
        }
        self.queries: list[tuple[str, int]] = []

    async def __call__(self, host: str, port: int) -> Sequence[str]:
        self.queries.append((host, port))
        if host not in self.answers:
            raise OSError(f"no answer for {host}")
        return self.answers[host]


@pytest.fixture
def resolver() -> FakeResolver:
    return FakeResolver(
        {
            "videos.example.com": ["93.184.215.14", "2606:2800:21f:cb07:6820:80da:af6b:8b2c"],
            "media.example.org": ["93.184.215.15"],
            "rebind.example.com": ["93.184.215.14", "127.0.0.1"],
            "metadata.example.com": ["169.254.169.254"],
            "lan.example.com": ["192.168.1.20"],
            "mapped.example.com": ["::ffff:10.0.0.1"],
            "zone.example.com": ["fe80::1%eth0"],
            "empty.example.com": [],
            "garbage.example.com": ["not-an-address"],
        }
    )
