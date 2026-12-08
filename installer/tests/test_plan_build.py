from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import pytest

from framehall_installer.detect.hardware import MemoryInfo
from framehall_installer.detect.network import NetworkInfo
from framehall_installer.detect.report import SystemReport
from framehall_installer.plan.plan import (
    StepKind,
    access_urls,
    build_plan,
    render_env,
    transcoder_memory_limit,
)
from framehall_installer.plan.runner import EventKind, PreviewRunner, RunEvent
from framehall_installer.plan.settings import (
    AccessMode,
    InstallMode,
    InstallSettings,
    MetadataLocale,
    TlsIssuer,
    default_settings,
    metadata_country,
    metadata_language,
    metadata_locale,
    normal_subnet,
    private_subnet,
)
from framehall_installer.plan.state import settings_from_dict, settings_to_dict
from tests.tui_support import fixture_report

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def _env(text: str) -> dict[str, str]:
    """Variables of a .env file whose values are all single-quoted."""
    pairs = (line.split("=", 1) for line in text.splitlines() if line and not line.startswith("#"))
    values = {}
    for key, value in pairs:
        quoted = re.fullmatch(r"'([^']*)'", value)
        assert quoted is not None, (key, value)
        values[key] = quoted.group(1)
    return values


# --- settings ----------------------------------------------------------------------------


def test_defaults_use_the_host_name_and_lan_addresses() -> None:
    report, _ = fixture_report()
    settings = default_settings(report, InstallMode.STANDARD)
    assert settings.access is AccessMode.HTTPS
    assert settings.tls_issuer is TlsIssuer.INTERNAL
    assert settings.data_root == "/srv/framehall"
    assert settings.site_addresses == ("1d007dee16b5", "172.17.0.2")
    # Clients that connect by IP address send no server name.
    assert settings.effective_tls_default_name == "172.17.0.2"
    assert settings.required_ports == (80, 443)


def test_defaults_without_network_information() -> None:
    report, _ = fixture_report()
    settings = default_settings(replace(report, network=None), InstallMode.ADVANCED)
    assert settings.site_addresses == ("localhost",)
    assert settings.effective_tls_default_name == "localhost"
    assert settings.mode is InstallMode.ADVANCED


@pytest.mark.parametrize(
    ("environ", "expected"),
    [
        ({"LANG": "de_DE.UTF-8"}, MetadataLocale("de-DE", "DE")),
        ({"LANG": "de_AT@euro"}, MetadataLocale("de-AT", "AT")),
        ({"LANG": "pt_BR"}, MetadataLocale("pt-BR", "BR")),
        ({"LC_MESSAGES": "fr_FR.UTF-8", "LANG": "de_DE.UTF-8"}, MetadataLocale("fr-FR", "FR")),
        ({"LC_ALL": "", "LANG": "nl_NL.UTF-8"}, MetadataLocale("nl-NL", "NL")),
        # The first variable set decides, as in the C library.
        ({"LC_ALL": "C.UTF-8", "LANG": "de_DE.UTF-8"}, None),
        ({"LANG": "C"}, None),
        ({"LANG": "POSIX"}, None),
        ({"LANG": "de"}, None),
        ({"LANG": "de_DE.UTF-8\nFRAMEHALL_IMAGE=evil"}, None),
        ({}, None),
    ],
)
def test_metadata_language_and_country_come_from_the_locale(
    environ: dict[str, str], expected: MetadataLocale | None
) -> None:
    assert metadata_locale(environ) == expected


def test_defaults_take_metadata_settings_from_the_locale() -> None:
    report, _ = fixture_report()
    plain = default_settings(report, InstallMode.STANDARD)
    assert (plain.metadata_language, plain.metadata_country) == ("en", "US")
    german = default_settings(
        report, InstallMode.STANDARD, locale=MetadataLocale(language="de-DE", country="DE")
    )
    assert (german.metadata_language, german.metadata_country) == ("de-DE", "DE")
    env = _env(render_env(german, report))
    assert env["FRAMEHALL_METADATA_LANGUAGE"] == "de-DE"
    assert env["FRAMEHALL_METADATA_COUNTRY"] == "DE"


def test_metadata_settings_take_only_what_core_accepts() -> None:
    assert metadata_language("de") == "de"
    assert metadata_language("de-DE") == "de-DE"
    assert metadata_country(" at ") == "AT"
    for language in ("DE", "de_DE", "de-de", "deu", "", "de-DE\n"):
        with pytest.raises(ValueError, match="not a language"):
            metadata_language(language)
    for country in ("D", "DEU", "D1", ""):
        with pytest.raises(ValueError, match="not a two-letter country"):
            metadata_country(country)


def test_direct_mode_needs_only_the_core_port() -> None:
    settings = InstallSettings(access=AccessMode.DIRECT, core_port=8081)
    assert settings.required_ports == (8081,)
    assert settings.effective_media_root == "/srv/framehall/media"


# --- plan ---------------------------------------------------------------------------------


def test_plan_on_a_system_with_docker() -> None:
    report, _ = fixture_report()
    plan = build_plan(default_settings(report, InstallMode.STANDARD), report)
    assert [step.kind for step in plan.steps] == [
        StepKind.PREPARE_DATA_ROOT,
        StepKind.WRITE_PROJECT,
        StepKind.PULL_IMAGES,
        StepKind.START,
        StepKind.CHECK_READY,
    ]
    assert plan.access_urls == ("https://1d007dee16b5/", "https://172.17.0.2/")
    assert plan.certificate_path == (
        "/srv/framehall/config/caddy/data/caddy/pki/authorities/local/root.crt"
    )
    assert "Files: compose.yaml, compose.caddy.yaml, caddy/Caddyfile, .env" in (
        plan.steps[1].details
    )


def test_plan_installs_docker_when_it_is_missing() -> None:
    report, _ = fixture_report("debian-13-docker.json")
    minimal, _ = fixture_report("debian-12-minimal.json")
    plan = build_plan(default_settings(minimal, InstallMode.STANDARD), minimal)
    assert plan.steps[0].kind is StepKind.INSTALL_DOCKER
    assert "Add Docker's APT repository for bookworm with its signing key" in plan.steps[0].details
    assert build_plan(default_settings(report, InstallMode.STANDARD), report).steps[0].kind is (
        StepKind.PREPARE_DATA_ROOT
    )


def test_plan_never_contains_secrets_and_public_certificates_have_no_ca_file() -> None:
    report, _ = fixture_report()
    settings = InstallSettings(
        site_addresses=("media.example.org",), tls_issuer=TlsIssuer.ACME, data_root="/data/fh/"
    )
    plan = build_plan(settings, report)
    assert plan.certificate_path is None
    assert plan.steps[0].title == "Prepare /data/fh"
    assert "password" not in plan.env_file.lower()


def test_env_for_https() -> None:
    env = _env(
        render_env(
            InstallSettings(
                site_addresses=("framehall.lan", "192.168.1.20"),
                media_root="/mnt/media",
                core_image="registry.example/framehall-core:1.0",
            )
        )
    )
    assert env == {
        "COMPOSE_FILE": "compose.yaml:compose.caddy.yaml",
        "FRAMEHALL_DATA_ROOT": "/srv/framehall",
        "FRAMEHALL_IMAGE": "registry.example/framehall-core:1.0",
        "FRAMEHALL_SERVER_NAME": "FRAMEHALL",
        "FRAMEHALL_METADATA_LANGUAGE": "en",
        "FRAMEHALL_METADATA_COUNTRY": "US",
        "FRAMEHALL_FRONTEND_SUBNET": "10.217.37.0/28",
        "FRAMEHALL_GATEWAY_SUBNET": "10.217.38.0/28",
        "FRAMEHALL_MEDIA_ROOT": "/mnt/media",
        "FRAMEHALL_SITE_ADDRESS": "framehall.lan, 192.168.1.20",
        "FRAMEHALL_TLS_ISSUER": "internal",
        "FRAMEHALL_TLS_DEFAULT_NAME": "192.168.1.20",
        "FRAMEHALL_HTTP_PORT": "80",
        "FRAMEHALL_HTTPS_PORT": "443",
    }


@pytest.mark.parametrize(("plain", "cookie"), [(False, "always"), (True, "auto")])
def test_env_for_direct_mode(plain: bool, cookie: str) -> None:
    settings = InstallSettings(
        access=AccessMode.DIRECT,
        core_bind="127.0.0.1",
        core_port=8081,
        trusted_proxies=("10.0.0.2", "10.0.0.3"),
        allow_plain_http=plain,
    )
    env = _env(render_env(settings))
    assert env["COMPOSE_FILE"] == "compose.yaml:compose.direct.yaml"
    assert env["FRAMEHALL_CORE_BIND"] == "127.0.0.1"
    assert env["FRAMEHALL_CORE_PORT"] == "8081"
    assert env["FRAMEHALL_TRUSTED_PROXIES"] == "10.0.0.2,10.0.0.3"
    assert env["FRAMEHALL_COOKIE_SECURE"] == cookie


def test_env_keys_match_the_deployment_files() -> None:
    """Every variable the installer writes is one the Compose project reads."""
    template = (DEPLOY / ".env.example").read_text(encoding="utf-8")
    documented = set(re.findall(r"^#?(COMPOSE_FILE|FRAMEHALL_[A-Z_]+)=", template, re.MULTILINE))
    compose = "".join(
        (DEPLOY / name).read_text(encoding="utf-8")
        for name in ("compose.yaml", "compose.caddy.yaml", "compose.direct.yaml")
    )
    used = set(re.findall(r"\$\{(FRAMEHALL_[A-Z_]+)", compose))
    written: set[str] = set()
    report, _ = fixture_report()
    for settings in (
        InstallSettings(media_root="/mnt/media"),
        InstallSettings(access=AccessMode.DIRECT),
    ):
        written |= set(_env(render_env(settings, report)))
    assert "FRAMEHALL_TRANSCODER_MEMORY_LIMIT" in written
    assert {"FRAMEHALL_METADATA_LANGUAGE", "FRAMEHALL_METADATA_COUNTRY"} <= written
    assert written <= documented
    assert written - {"COMPOSE_FILE"} <= used


def _with_memory(total_gib: float) -> SystemReport:
    report, _ = fixture_report()
    memory = MemoryInfo(
        total_bytes=int(total_gib * 1024**3),
        available_bytes=None,
        swap_total_bytes=None,
        swap_free_bytes=None,
    )
    return replace(report, memory=memory)


@pytest.mark.parametrize(
    ("total_gib", "limit"),
    [(64, "8192m"), (16, "8192m"), (12, "6144m"), (6, "3072m"), (3, "2048m"), (1, "2048m")],
)
def test_the_transcoder_gets_half_the_memory_from_2_to_8_gib(total_gib: float, limit: str) -> None:
    report = _with_memory(total_gib)
    assert transcoder_memory_limit(report) == limit
    env = _env(render_env(InstallSettings(), report))
    assert env["FRAMEHALL_TRANSCODER_MEMORY_LIMIT"] == limit


def test_unknown_memory_keeps_the_compose_default() -> None:
    report, _ = fixture_report()
    assert transcoder_memory_limit(replace(report, memory=None)) is None
    assert transcoder_memory_limit(None) is None
    assert "FRAMEHALL_TRANSCODER_MEMORY_LIMIT" not in render_env(InstallSettings())


def test_access_urls() -> None:
    report, _ = fixture_report()
    https = InstallSettings(site_addresses=("framehall.lan", "fd00::20"), https_port=8443)
    assert access_urls(https, report) == ("https://framehall.lan:8443/", "https://[fd00::20]:8443/")
    direct = InstallSettings(access=AccessMode.DIRECT, core_port=8080)
    assert access_urls(direct, report) == ("http://172.17.0.2:8080/",)
    assert access_urls(replace(direct, core_bind="127.0.0.1"), report) == (
        "http://127.0.0.1:8080/",
    )
    no_lan = replace(
        report,
        network=NetworkInfo(
            hostname=None, interfaces=(), default_gateway=None, default_interface=None, source="ip"
        ),
    )
    assert access_urls(direct, no_lan) == ("http://localhost:8080/",)


# --- preview runner ---------------------------------------------------------------------------


def test_preview_runner_reports_every_step_and_changes_nothing() -> None:
    report, _ = fixture_report()
    plan = build_plan(default_settings(report, InstallMode.STANDARD), report)
    events: list[RunEvent] = []
    PreviewRunner().run(plan, events.append, lambda: False)
    kinds = [event.kind for event in events]
    assert kinds.count(EventKind.STEP_STARTED) == len(plan.steps)
    assert kinds.count(EventKind.STEP_FINISHED) == len(plan.steps)
    assert kinds[-1] is EventKind.FINISHED
    assert events[-1].message == "Preview complete: 5 steps. Nothing was changed."
    logs = [event.message for event in events if event.kind is EventKind.LOG]
    assert all(message.startswith("would: ") for message in logs)


def test_preview_runner_stops_before_the_next_step() -> None:
    report, _ = fixture_report()
    plan = build_plan(default_settings(report, InstallMode.STANDARD), report)
    events: list[RunEvent] = []
    PreviewRunner().run(
        plan,
        events.append,
        lambda: any(event.kind is EventKind.STEP_FINISHED for event in events),
    )
    assert [event.kind for event in events if event.kind is not EventKind.LOG] == [
        EventKind.STEP_STARTED,
        EventKind.STEP_FINISHED,
        EventKind.ABORTED,
    ]
    assert events[-1].message == "Stopped before step 2. Nothing was changed."


def test_preview_runner_waits_between_steps() -> None:
    report, _ = fixture_report()
    plan = build_plan(default_settings(report, InstallMode.STANDARD), report)
    pauses: list[float] = []
    PreviewRunner(step_delay=0.25, sleep=pauses.append).run(plan, lambda _: None, lambda: False)
    assert pauses == [0.25] * len(plan.steps)


def test_a_subnet_is_a_private_network_and_reaches_the_env() -> None:
    assert private_subnet(" 10.217.39.0/28 ") == "10.217.39.0/28"
    assert private_subnet("192.168.250.0/29") == "192.168.250.0/29"
    assert private_subnet("172.30.0.0/16") == "172.30.0.0/16"
    for text in ("10.217.38.5/28", "10.0.0.0/30", "100.64.0.0/28", "fd00::/64", ""):
        with pytest.raises(ValueError, match=r"is (not|an address)"):
            private_subnet(text)
    report, _ = fixture_report("debian-12-docker.json")
    settings = replace(
        default_settings(report, InstallMode.STANDARD),
        frontend_subnet="10.9.7.0/28",
        gateway_subnet="10.9.8.0/28",
    )
    env = _env(render_env(settings, report))
    assert env["FRAMEHALL_FRONTEND_SUBNET"] == "10.9.7.0/28"
    assert env["FRAMEHALL_GATEWAY_SUBNET"] == "10.9.8.0/28"


@pytest.mark.parametrize(
    "text", ["10.217.39.0/255.255.255.240", "10.217.39.0/0.0.0.15", " 10.217.39.0/28 "]
)
def test_a_subnet_reaches_the_env_in_the_form_docker_takes(text: str) -> None:
    # Docker refuses a netmask form that Python accepts (Security GS-1).
    assert private_subnet(text) == "10.217.39.0/28"
    assert normal_subnet(text) == "10.217.39.0/28"
    settings = replace(InstallSettings(), frontend_subnet=text, gateway_subnet=text)
    env = _env(render_env(settings))
    assert env["FRAMEHALL_FRONTEND_SUBNET"] == "10.217.39.0/28"
    assert env["FRAMEHALL_GATEWAY_SUBNET"] == "10.217.39.0/28"


def test_a_wrong_subnet_stays_as_typed_for_the_checks() -> None:
    assert normal_subnet(" 10.217.39.5/28 ") == "10.217.39.5/28"
    assert normal_subnet("my network") == "my network"


def test_a_state_file_from_before_the_subnets_gets_the_defaults() -> None:
    data = settings_to_dict(InstallSettings())
    del data["frontend_subnet"]
    del data["gateway_subnet"]
    settings = settings_from_dict(data)
    assert settings.frontend_subnet == "10.217.37.0/28"
    assert settings.gateway_subnet == "10.217.38.0/28"
