"""Version numbers as reported by system tools."""

from __future__ import annotations

import re
from dataclasses import dataclass

_VERSION_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")


@dataclass(frozen=True, slots=True, order=True)
class Version:
    major: int
    minor: int
    patch: int = 0

    @classmethod
    def parse(cls, text: str | None) -> Version | None:
        """First ``major.minor[.patch]`` in ``text`` (``v2.26.1``, ``5:29.9.3-1~debian``)."""
        if not text:
            return None
        # Debian package versions may start with an epoch ("5:29.9.3-1").
        match = _VERSION_RE.search(text.split(":", 1)[-1] if re.match(r"^\d+:", text) else text)
        if match is None:
            return None
        major, minor, patch = match.groups()
        return cls(int(major), int(minor), int(patch or 0))

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"
