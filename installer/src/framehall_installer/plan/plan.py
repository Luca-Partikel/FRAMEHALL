"""The installation plan: every step the installer would take, for review first.

The plan describes the deployment from ``deploy/`` (docs/DEPLOYMENT.md,
"Production Compose"). The preview runner walks through it; the executor
(``executor.py``) carries it out.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from framehall_installer.detect.docker import DockerState
from framehall_installer.detect.report import SystemReport
from framehall_installer.plan.ready import ready_target
from framehall_installer.plan.settings import AccessMode, InstallSettings, TlsIssuer, normal_subnet

CA_ROOT_CERTIFICATE = "config/caddy/data/caddy/pki/authorities/local/root.crt"

# The transcoder's memory cap (FRAMEHALL_TRANSCODER_MEMORY_LIMIT): half the
# server's memory, between 2 GiB and Compose's default of 8 GiB, so that it
# still binds on a small server (Security TL-2).
MIB = 1024**2
TRANSCODER_MEMORY_MINIMUM_MIB = 2 * 1024
TRANSCODER_MEMORY_DEFAULT_MIB = 8 * 1024


class StepKind(StrEnum):
    INSTALL_DOCKER = "install_docker"
    PREPARE_DATA_ROOT = "prepare_data_root"
    WRITE_PROJECT = "write_project"
    PULL_IMAGES = "pull_images"
    START = "start"
    CHECK_READY = "check_ready"


@dataclass(frozen=True, slots=True, kw_only=True)
class Step:
    kind: StepKind
    title: str
    details: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Plan:
    settings: InstallSettings
    steps: tuple[Step, ...]
    env_file: str
    access_urls: tuple[str, ...]
    # Root certificate of the internal CA, for the devices to trust.
    certificate_path: str | None
    # A TMDB key to store while preparing the data root; never shown or saved.
    tmdb_key: str | None = field(default=None, repr=False)


def access_file(settings: InstallSettings) -> str:
    return "compose.caddy.yaml" if settings.access is AccessMode.HTTPS else "compose.direct.yaml"


def transcoder_memory_limit(report: SystemReport | None) -> str | None:
    """Half the server's memory, from 2 GiB to 8 GiB; None when it is unknown."""
    if report is None or report.memory is None:
        return None
    half = report.memory.total_bytes // 2 // MIB
    limit = min(max(half, TRANSCODER_MEMORY_MINIMUM_MIB), TRANSCODER_MEMORY_DEFAULT_MIB)
    return f"{limit}m"


# Every variable that env_values can write. The installer rewrites them from
# its settings; any other line of an installation's .env is the
# administrator's own and stays (plan/project.py).
MANAGED_ENV_VARIABLES = frozenset(
    {
        "COMPOSE_FILE",
        "FRAMEHALL_DATA_ROOT",
        "FRAMEHALL_IMAGE",
        "FRAMEHALL_SERVER_NAME",
        "FRAMEHALL_METADATA_LANGUAGE",
        "FRAMEHALL_METADATA_COUNTRY",
        "FRAMEHALL_FRONTEND_SUBNET",
        "FRAMEHALL_GATEWAY_SUBNET",
        "FRAMEHALL_MEDIA_ROOT",
        "FRAMEHALL_SITE_ADDRESS",
        "FRAMEHALL_TLS_ISSUER",
        "FRAMEHALL_TLS_DEFAULT_NAME",
        "FRAMEHALL_HTTP_PORT",
        "FRAMEHALL_HTTPS_PORT",
        "FRAMEHALL_CORE_BIND",
        "FRAMEHALL_CORE_PORT",
        "FRAMEHALL_TRUSTED_PROXIES",
        "FRAMEHALL_COOKIE_SECURE",
        "FRAMEHALL_TRANSCODER_MEMORY_LIMIT",
    }
)


def env_values(
    settings: InstallSettings, report: SystemReport | None = None
) -> list[tuple[str, str]]:
    """The project's .env variables (deploy/.env.example). Never a secret.

    With the system report, the values that depend on the server, too.
    """
    values = [
        ("COMPOSE_FILE", f"compose.yaml:{access_file(settings)}"),
        ("FRAMEHALL_DATA_ROOT", settings.data_root),
        ("FRAMEHALL_IMAGE", settings.core_image),
        ("FRAMEHALL_SERVER_NAME", settings.server_name),
        ("FRAMEHALL_METADATA_LANGUAGE", settings.metadata_language),
        ("FRAMEHALL_METADATA_COUNTRY", settings.metadata_country),
        ("FRAMEHALL_FRONTEND_SUBNET", normal_subnet(settings.frontend_subnet)),
        ("FRAMEHALL_GATEWAY_SUBNET", normal_subnet(settings.gateway_subnet)),
    ]
    if settings.media_root is not None:
        values.append(("FRAMEHALL_MEDIA_ROOT", settings.media_root))
    if settings.access is AccessMode.HTTPS:
        values += [
            ("FRAMEHALL_SITE_ADDRESS", ", ".join(settings.site_addresses)),
            ("FRAMEHALL_TLS_ISSUER", settings.tls_issuer.value),
            ("FRAMEHALL_TLS_DEFAULT_NAME", settings.effective_tls_default_name),
            ("FRAMEHALL_HTTP_PORT", str(settings.http_port)),
            ("FRAMEHALL_HTTPS_PORT", str(settings.https_port)),
        ]
    else:
        values += [
            ("FRAMEHALL_CORE_BIND", settings.core_bind),
            ("FRAMEHALL_CORE_PORT", str(settings.core_port)),
            ("FRAMEHALL_TRUSTED_PROXIES", ",".join(settings.trusted_proxies)),
            ("FRAMEHALL_COOKIE_SECURE", "auto" if settings.allow_plain_http else "always"),
        ]
    memory = transcoder_memory_limit(report)
    if memory is not None:
        values.append(("FRAMEHALL_TRANSCODER_MEMORY_LIMIT", memory))
    return values


def _unsafe_character(value: str) -> str | None:
    for character in value:
        if ord(character) < 32 or ord(character) == 127:
            return "a control character"
    if "'" in value:
        return "a single quote (')"
    return None


@dataclass(frozen=True, slots=True)
class EnvProblem:
    message: str
    directory: bool  # a storage setting (else a network or image setting)


def env_problems(settings: InstallSettings) -> list[EnvProblem]:
    """Values that the .env file or Compose cannot carry unchanged.

    Every value is written single-quoted, which Compose reads literally: no
    ``$`` interpolation, no `` #`` comment. A single quote cannot be written
    that way, a control character (a newline above all) would end the
    variable, and a ``:`` in a directory would split Compose's volume
    definitions.
    """
    problems: list[EnvProblem] = []
    named = [
        ("data directory", settings.data_root, True),
        ("media directory", settings.media_root or "", True),
        ("Core image", settings.core_image, False),
        ("server name", settings.server_name, False),
        ("default certificate name", settings.effective_tls_default_name, False),
        ("Core address", settings.core_bind, False),
        *(("site address", address, False) for address in settings.site_addresses),
        *(("trusted proxy", proxy, False) for proxy in settings.trusted_proxies),
    ]
    for label, value, is_directory in named:
        reason = _unsafe_character(value)
        if reason is None and is_directory and ":" in value:
            reason = "a colon (:)"
        if reason is not None:
            problems.append(EnvProblem(f"The {label} {value!r} contains {reason}.", is_directory))
    return problems


def render_env(settings: InstallSettings, report: SystemReport | None = None) -> str:
    """The project's .env, every value single-quoted (literal in Compose).

    A value with a problem from ``env_problems`` blocks the installation; it is
    shown escaped here for the review and never written (the executor checks).
    """
    lines = ["# Written by the FRAMEHALL installer. Secrets are files in config/secrets/."]
    for name, value in env_values(settings, report):
        if _unsafe_character(value) is not None:
            value = value.encode("unicode_escape").decode("ascii").replace("'", "\\'")
        lines.append(f"{name}='{value}'")
    return "\n".join(lines) + "\n"


def _url(scheme: str, address: str, port: int, default_port: int) -> str:
    host = f"[{address}]" if ":" in address else address
    suffix = "" if port == default_port else f":{port}"
    return f"{scheme}://{host}{suffix}/"


def access_urls(settings: InstallSettings, report: SystemReport) -> tuple[str, ...]:
    if settings.access is AccessMode.HTTPS:
        return tuple(
            _url("https", address, settings.https_port, 443) for address in settings.site_addresses
        )
    if settings.core_bind in ("0.0.0.0", "::"):  # noqa: S104 - comparing, not binding
        addresses = report.network.lan_addresses if report.network is not None else ()
        addresses = addresses or ("localhost",)
    else:
        addresses = (settings.core_bind,)
    return tuple(_url("http", address, settings.core_port, 80) for address in addresses)


def build_plan(
    settings: InstallSettings, report: SystemReport, *, tmdb_key: str | None = None
) -> Plan:
    root = settings.data_root.rstrip("/") or "/"
    https = settings.access is AccessMode.HTTPS
    steps: list[Step] = []

    docker = report.docker
    if docker is not None and docker.state is DockerState.NOT_INSTALLED:
        codename = (
            report.operating_system.version_codename if report.operating_system else None
        ) or "this release"
        steps.append(
            Step(
                kind=StepKind.INSTALL_DOCKER,
                title="Install Docker Engine and the Compose plugin",
                details=(
                    f"Add Docker's APT repository for {codename} with its signing key",
                    "Install docker-ce, docker-ce-cli, containerd.io and docker-compose-plugin",
                    "Enable and start the docker service",
                ),
            )
        )

    media = settings.effective_media_root
    steps.append(
        Step(
            kind=StepKind.PREPARE_DATA_ROOT,
            title=f"Prepare {root}",
            details=(
                "Create the missing directories (config, database, media, downloads, "
                "metadata, profiles, transcode, cache, sources, backups, logs), each owned "
                "by the service that uses it",
                f"Media directory: {media}"
                + (" (existing directory, only read)" if settings.media_root else ""),
                "Generate the database and Valkey passwords (256 bits each) into "
                "config/secrets, readable only by the service that uses them and never "
                "shown or logged",
                *(
                    (
                        "Store the TMDB key in config/secrets/tmdb_api_key, readable only by "
                        "Core and the metadata worker and never shown or logged",
                    )
                    if tmdb_key
                    else ()
                ),
                "Nothing that already exists is changed"
                + (", except the TMDB key" if tmdb_key else ""),
            ),
        )
    )
    project_files = ["compose.yaml", access_file(settings)]
    if https:
        project_files.append("caddy/Caddyfile")
    project_files.append(".env")
    steps.append(
        Step(
            kind=StepKind.WRITE_PROJECT,
            title=f"Write the Compose project to {root}/config/compose",
            details=(
                f"Files: {', '.join(project_files)}",
                "Access: "
                + (
                    "HTTPS through FRAMEHALL's Caddy, "
                    + (
                        "certificates from its own certificate authority"
                        if settings.tls_issuer is TlsIssuer.INTERNAL
                        else "public certificate (ACME)"
                    )
                    if https
                    else "Core on port "
                    + str(settings.core_port)
                    + (" with plain HTTP allowed" if settings.allow_plain_http else "")
                ),
            ),
        )
    )
    images = [f"FRAMEHALL Core: {settings.core_image}", "PostgreSQL 17", "Valkey 8"]
    if https:
        images.append("Caddy 2")
    steps.append(
        Step(
            kind=StepKind.PULL_IMAGES,
            title="Download the container images",
            details=(", ".join(images), "Images are pinned by digest in compose.yaml"),
        )
    )
    steps.append(
        Step(
            kind=StepKind.START,
            title="Start FRAMEHALL",
            details=(
                "docker compose up --detach --wait in config/compose",
                "The database migrations run before Core starts",
            ),
        )
    )
    urls = access_urls(settings, report)
    steps.append(
        Step(
            kind=StepKind.CHECK_READY,
            title="Check that FRAMEHALL is ready",
            # The address the executor asks, from this machine (plan/ready.py).
            details=(f"GET {ready_target(settings, None).url}",),
        )
    )
    certificate = (
        f"{root}/{CA_ROOT_CERTIFICATE}"
        if https and settings.tls_issuer is TlsIssuer.INTERNAL
        else None
    )
    return Plan(
        settings=settings,
        steps=tuple(steps),
        env_file=render_env(settings, report),
        access_urls=urls,
        certificate_path=certificate,
        tmdb_key=tmdb_key or None,
    )
