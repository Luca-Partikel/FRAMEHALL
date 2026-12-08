"""What the administrator chooses, with defaults taken from the system report.

The settings are plain data. The checks (``checks.py``) say whether they can
be installed on the detected system; the plan (``plan.py``) lists the steps
that would apply them.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum

from framehall_installer.detect.installation import DEFAULT_DATA_ROOT
from framehall_installer.detect.report import SystemReport

# Until releases publish an image (ADR-0011, ADR-0014), the installer uses an
# image built from source: docker build --tag framehall-core:local core/
DEVELOPMENT_CORE_IMAGE = "framehall-core:local"

# Language of titles and overviews from the metadata providers, and the country
# whose age ratings apply (FRAMEHALL_METADATA_LANGUAGE, _COUNTRY), when the
# locale names neither.
DEFAULT_METADATA_LANGUAGE = "en"
DEFAULT_METADATA_COUNTRY = "US"
# de_DE, de_DE.UTF-8, de_DE@euro: a language and a country; "C", "POSIX",
# C.UTF-8 and a bare "de" name no country.
_LOCALE = re.compile(r"([a-z]{2})_([A-Z]{2})(?:[.@].*)?")
# What Core accepts (FRAMEHALL_METADATA_LANGUAGE, _COUNTRY).
_LANGUAGE = re.compile(r"[a-z]{2}(-[A-Z]{2})?")
_COUNTRY = re.compile(r"[A-Z]{2}")


class InstallMode(StrEnum):
    """Standard asks only what cannot be guessed; advanced shows every setting."""

    STANDARD = "standard"
    ADVANCED = "advanced"


class AccessMode(StrEnum):
    """How clients reach FRAMEHALL (deploy/compose.caddy.yaml or compose.direct.yaml)."""

    HTTPS = "https"
    DIRECT = "direct"


class TlsIssuer(StrEnum):
    """Where the managed Caddy gets its certificates."""

    INTERNAL = "internal"
    ACME = "acme"


@dataclass(frozen=True, slots=True, kw_only=True)
class InstallSettings:
    mode: InstallMode = InstallMode.STANDARD
    data_root: str = DEFAULT_DATA_ROOT
    # None: <data_root>/media.
    media_root: str | None = None
    access: AccessMode = AccessMode.HTTPS
    site_addresses: tuple[str, ...] = ("localhost",)
    tls_issuer: TlsIssuer = TlsIssuer.INTERNAL
    # None: the first IP address among the site addresses, else the first address.
    tls_default_name: str | None = None
    http_port: int = 80
    https_port: int = 443
    core_bind: str = "0.0.0.0"  # noqa: S104 - published on purpose in direct mode
    core_port: int = 8080
    trusted_proxies: tuple[str, ...] = ()
    # Direct mode only: browser logins over plain HTTP (FRAMEHALL_COOKIE_SECURE=auto).
    allow_plain_http: bool = False
    server_name: str = "FRAMEHALL"
    core_image: str = DEVELOPMENT_CORE_IMAGE
    metadata_language: str = DEFAULT_METADATA_LANGUAGE
    metadata_country: str = DEFAULT_METADATA_COUNTRY

    @property
    def effective_media_root(self) -> str:
        return self.media_root or f"{self.data_root.rstrip('/')}/media"

    @property
    def effective_tls_default_name(self) -> str:
        if self.tls_default_name:
            return self.tls_default_name
        for address in self.site_addresses:
            if is_ip_address(address):
                return address
        return self.site_addresses[0] if self.site_addresses else "localhost"

    @property
    def required_ports(self) -> tuple[int, ...]:
        """Host ports this configuration publishes."""
        if self.access is AccessMode.HTTPS:
            return (self.http_port, self.https_port)
        return (self.core_port,)


@dataclass(frozen=True, slots=True)
class MetadataLocale:
    language: str  # de-DE
    country: str  # DE


def metadata_language(text: str) -> str:
    """A language like ``de`` or ``de-DE``; ``ValueError`` otherwise."""
    if not _LANGUAGE.fullmatch(text):
        msg = f"{text!r} is not a language like de or de-DE"
        raise ValueError(msg)
    return text


def metadata_country(text: str) -> str:
    """A two-letter country code like ``DE``, in capitals; ``ValueError`` otherwise."""
    country = text.strip().upper()
    if not _COUNTRY.fullmatch(country):
        msg = f"{text!r} is not a two-letter country code like DE"
        raise ValueError(msg)
    return country


def metadata_locale(environ: Mapping[str, str]) -> MetadataLocale | None:
    """The language and country of the administrator's locale, if it names both.

    The variables count in the order the C library reads them for messages:
    the first one set decides, so ``LC_ALL=C`` keeps the defaults even with a
    ``LANG`` that names a country.
    """
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = environ.get(name, "")
        if not value:
            continue
        match = _LOCALE.fullmatch(value)
        if match is None:
            return None
        language, country = match.groups()
        return MetadataLocale(language=f"{language}-{country}", country=country)
    return None


def is_ip_address(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


def default_settings(
    report: SystemReport, mode: InstallMode, *, locale: MetadataLocale | None = None
) -> InstallSettings:
    """Settings that work on this system without further questions.

    HTTPS with Caddy's internal certificate authority is the default
    (ADR-0015). Clients can use the host name and every LAN address; the
    first LAN address answers clients that connect by IP address. Metadata
    comes in the language and with the age ratings of the administrator's
    locale, else in English with US ratings.
    """
    names: list[str] = []
    network = report.network
    if network is not None:
        hostname = (network.hostname or "").strip()
        if hostname and hostname != "localhost":
            names.append(hostname)
        names.extend(network.lan_addresses)
    if not names:
        names.append("localhost")
    data_root = (
        report.data_root_space.path if report.data_root_space is not None else DEFAULT_DATA_ROOT
    )
    settings = InstallSettings(
        mode=mode,
        data_root=data_root,
        site_addresses=tuple(dict.fromkeys(names)),
    )
    if locale is not None:
        settings = replace(
            settings, metadata_language=locale.language, metadata_country=locale.country
        )
    return settings
