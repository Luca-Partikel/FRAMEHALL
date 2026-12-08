"""Behaviour of the installer screens: navigation, state, blocking errors, abort."""

from __future__ import annotations

import threading
from collections.abc import Callable

from textual.pilot import Pilot
from textual.widgets import Button, Checkbox, Input, RadioButton

from framehall_installer.detect.installation import ExistingInstallation
from framehall_installer.plan.plan import Plan
from framehall_installer.plan.runner import EventKind, RunEvent
from framehall_installer.plan.settings import AccessMode, InstallMode, TlsIssuer
from framehall_installer.tui import help as help_texts
from framehall_installer.tui.app import InstallerApp
from framehall_installer.tui.screens import (
    ConfirmScreen,
    HelpScreen,
    MetadataScreen,
    NetworkScreen,
    ProgressScreen,
    ReviewScreen,
    StorageScreen,
    SystemScreen,
    WelcomeScreen,
)
from tests.tui_support import make_app, run_app, screen_text, settle

Check = Callable[[InstallerApp, Pilot[None]], object]

# Made up, in the form of a TMDB API read access token.
TMDB_TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJhdWQiOiJmcmFtZWhhbGwtdGVzdCJ9.c2lnbmF0dXJlLWZvci10ZXN0cw"  # noqa: S105 - made up


def _button(app: InstallerApp, selector: str) -> Button:
    return app.screen.query_one(selector, Button)


def test_standard_flow_previews_the_plan_and_exits_cleanly() -> None:
    app = make_app()

    async def check(app: InstallerApp, pilot: Pilot[None]) -> None:
        screen = app.screen
        assert isinstance(screen, ProgressScreen)
        assert screen.outcome is EventKind.FINISHED
        assert screen.states == ["done"] * len(screen.plan.steps)
        assert _button(app, "#abort").disabled
        await pilot.click("#close")
        await settle(pilot)

    run_app(app, ["#standard", "#continue", "#continue", "#install"], check)
    assert app.settings.mode is InstallMode.STANDARD
    assert app.return_code == 0


def test_escape_goes_back_one_step() -> None:
    async def check(app: InstallerApp, pilot: Pilot[None]) -> None:
        assert isinstance(app.screen, ReviewScreen)
        await pilot.press("escape")
        await settle(pilot)
        assert isinstance(app.screen, MetadataScreen)
        await pilot.press("escape")
        await settle(pilot)
        assert isinstance(app.screen, SystemScreen)
        await pilot.press("escape")
        await settle(pilot)
        assert isinstance(app.screen, WelcomeScreen)

    run_app(make_app(), ["#standard", "#continue", "#continue"], check)


def test_check_mode_only_shows_the_system() -> None:
    async def check(app: InstallerApp, pilot: Pilot[None]) -> None:
        assert isinstance(app.screen, SystemScreen)
        assert not app.screen.query("#continue")

    run_app(make_app(), ["#check"], check)


def test_errors_disable_the_install_button() -> None:
    async def check(app: InstallerApp, pilot: Pilot[None]) -> None:
        assert isinstance(app.screen, ReviewScreen)
        assert _button(app, "#install").disabled

    run_app(
        make_app(change={"running_as_root": False}), ["#standard", "#continue", "#continue"], check
    )


def test_existing_installation_disables_new_installations() -> None:
    existing = ExistingInstallation(
        data_root="/srv/framehall",
        data_root_exists=True,
        directories=("config",),
        containers=(),
        volumes=(),
    )

    async def check(app: InstallerApp, pilot: Pilot[None]) -> None:
        assert _button(app, "#standard").disabled
        assert _button(app, "#advanced").disabled
        assert not _button(app, "#check").disabled

    run_app(make_app(change={"existing_installation": existing}), [], check)


def test_storage_screen_updates_settings_and_blocks_on_errors() -> None:
    async def check(app: InstallerApp, pilot: Pilot[None]) -> None:
        assert isinstance(app.screen, StorageScreen)
        app.screen.query_one("#data-root", Input).value = "/data/framehall"
        await settle(pilot)
        assert app.settings.data_root == "/data/framehall"
        assert app.screen.query_one("#media-root", Input).placeholder == "/data/framehall/media"
        assert not _button(app, "#continue").disabled

        app.screen.query_one("#media-root", Input).value = "/srv/no-such-media"
        await settle(pilot)
        assert app.settings.media_root == "/srv/no-such-media"
        assert _button(app, "#continue").disabled

        app.screen.query_one("#media-root", Input).value = ""
        await settle(pilot)
        assert app.settings.media_root is None
        assert not _button(app, "#continue").disabled

    run_app(make_app(), ["#advanced", "#continue"], check)


def test_network_screen_switches_modes() -> None:
    async def check(app: InstallerApp, pilot: Pilot[None]) -> None:
        screen = app.screen
        assert isinstance(screen, NetworkScreen)
        assert screen.query_one("#https-options").display
        assert not screen.query_one("#direct-options").display

        await pilot.click("#direct")
        await settle(pilot)
        assert app.settings.access is AccessMode.DIRECT
        assert not screen.query_one("#https-options").display
        assert screen.query_one("#direct-options").display
        assert not _button(app, "#continue").disabled  # a warning, not an error

        screen.query_one("#plain-http", Checkbox).value = True
        await settle(pilot)
        assert app.settings.allow_plain_http
        assert "FRAMEHALL_COOKIE_SECURE='auto'" in app.plan().env_file

    run_app(make_app(), ["#advanced", "#continue", "#continue"], check)


def test_the_internal_networks_can_be_changed_on_the_network_screen() -> None:
    async def check(app: InstallerApp, pilot: Pilot[None]) -> None:
        screen = app.screen
        assert isinstance(screen, NetworkScreen)
        frontend = screen.query_one("#frontend-subnet", Input)
        subnet = screen.query_one("#gateway-subnet", Input)
        assert frontend.value == "10.217.37.0/28"
        assert subnet.value == "10.217.38.0/28"
        subnet.value = "10.217.38.0/30"
        await settle(pilot)
        assert app.settings.gateway_subnet == "10.217.38.0/30"
        assert _button(app, "#continue").disabled
        assert "The downloader's network:" in screen_text(app)
        subnet.value = " 10.217.39.0/28 "
        await settle(pilot)
        assert app.settings.gateway_subnet == "10.217.39.0/28"
        assert not _button(app, "#continue").disabled
        frontend.value = "10.217.39.0/28"
        await settle(pilot)
        assert _button(app, "#continue").disabled
        assert "overlaps the downloader's network" in screen_text(app)
        # A netmask form passes, but .env and the review get the form Docker takes.
        frontend.value = "10.217.40.0/255.255.255.240"
        await settle(pilot)
        assert app.settings.frontend_subnet == "10.217.40.0/28"
        assert not _button(app, "#continue").disabled
        env = app.plan().env_file
        assert "FRAMEHALL_FRONTEND_SUBNET='10.217.40.0/28'" in env
        assert "FRAMEHALL_GATEWAY_SUBNET='10.217.39.0/28'" in env
        await pilot.click("#continue")
        await settle(pilot)
        await pilot.click("#continue")
        await settle(pilot)
        assert isinstance(app.screen, ReviewScreen)
        text = screen_text(app)
        assert "Caddy-Core network  10.217.40.0/28" in text
        assert "Downloader network  10.217.39.0/28" in text

    run_app(make_app(), ["#advanced", "#continue", "#continue"], check)


def test_public_certificate_for_an_ip_address_is_refused() -> None:
    async def check(app: InstallerApp, pilot: Pilot[None]) -> None:
        screen = app.screen
        assert isinstance(screen, NetworkScreen)
        await pilot.click("#acme")
        await settle(pilot)
        assert screen.query_one("#acme", RadioButton).value
        assert app.settings.tls_issuer is TlsIssuer.ACME
        assert _button(app, "#continue").disabled

        screen.query_one("#site-addresses", Input).value = "media.example.org"
        await settle(pilot)
        assert app.settings.site_addresses == ("media.example.org",)
        assert not _button(app, "#continue").disabled

        screen.query_one("#https-port", Input).value = "8443"
        await settle(pilot)
        assert app.settings.https_port == 8443
        assert _button(app, "#continue").disabled

    run_app(make_app(), ["#advanced", "#continue", "#continue"], check)


def test_the_tmdb_key_goes_into_the_plan_but_never_onto_the_screen() -> None:
    async def check(app: InstallerApp, pilot: Pilot[None]) -> None:
        screen = app.screen
        assert isinstance(screen, MetadataScreen)
        assert app.tmdb_key is None
        assert "TMDB: no key, shows only." in screen_text(app)

        screen.query_one("#tmdb-key", Input).value = f"  {TMDB_TOKEN}  "
        screen.query_one("#language", Input).value = "de-DE"
        screen.query_one("#country", Input).value = "de"
        await settle(pilot)
        assert app.tmdb_key == TMDB_TOKEN
        assert app.settings.metadata_language == "de-DE"
        assert app.settings.metadata_country == "DE"
        assert not _button(app, "#continue").disabled
        text = screen_text(app)
        assert "TMDB: key given." in text
        assert TMDB_TOKEN[:12] not in text

        plan = app.plan()
        assert plan.tmdb_key == TMDB_TOKEN
        assert "FRAMEHALL_METADATA_LANGUAGE='de-DE'" in plan.env_file
        assert "FRAMEHALL_METADATA_COUNTRY='DE'" in plan.env_file
        assert TMDB_TOKEN not in plan.env_file
        assert TMDB_TOKEN not in repr(plan)

        await pilot.click("#continue")
        await settle(pilot)
        assert isinstance(app.screen, ReviewScreen)
        text = screen_text(app)
        assert "TMDB key given" in text
        assert TMDB_TOKEN[:12] not in text

        # Back on the screen, the key is still there, hidden.
        await pilot.press("escape")
        await settle(pilot)
        assert isinstance(app.screen, MetadataScreen)
        assert app.screen.query_one("#tmdb-key", Input).value.strip() == TMDB_TOKEN
        assert TMDB_TOKEN[:12] not in screen_text(app)

    run_app(make_app(), ["#standard", "#continue"], check)


def test_wrong_metadata_values_block_the_next_step() -> None:
    async def check(app: InstallerApp, pilot: Pilot[None]) -> None:
        screen = app.screen
        assert isinstance(screen, MetadataScreen)
        key = screen.query_one("#tmdb-key", Input)
        key.value = "my-tmdb-password"
        await settle(pilot)
        assert _button(app, "#continue").disabled
        text = screen_text(app)
        assert "The TMDB key:" in text
        assert "my-tmdb-password" not in text

        key.value = ""
        await settle(pilot)
        assert app.tmdb_key is None
        assert not _button(app, "#continue").disabled

        language = screen.query_one("#language", Input)
        language.value = "German"
        await settle(pilot)
        assert _button(app, "#continue").disabled
        assert "The metadata language" in screen_text(app)
        language.value = "de"
        await settle(pilot)
        assert not _button(app, "#continue").disabled

        screen.query_one("#country", Input).value = "Germany"
        await settle(pilot)
        assert app.settings.metadata_country == "Germany"
        assert _button(app, "#continue").disabled

    run_app(make_app(), ["#standard", "#continue"], check)


def test_help_shows_the_text_of_the_current_screen() -> None:
    async def check(app: InstallerApp, pilot: Pilot[None]) -> None:
        assert isinstance(app.screen, HelpScreen)
        assert app.screen.text == help_texts.STORAGE
        await pilot.press("escape")
        await settle(pilot)
        assert isinstance(app.screen, StorageScreen)

    run_app(make_app(), ["#advanced", "#continue", "key:f1"], check)


def test_quit_asks_first() -> None:
    async def check(app: InstallerApp, pilot: Pilot[None]) -> None:
        assert isinstance(app.screen, ConfirmScreen)
        await pilot.click("#cancel")
        await settle(pilot)
        assert isinstance(app.screen, SystemScreen)
        await pilot.press("ctrl+q")
        await settle(pilot)
        await pilot.click("#confirm")
        await settle(pilot)

    app = make_app()
    run_app(app, ["#standard", "key:ctrl+q"], check)
    assert app.return_code == 1


class BlockingRunner:
    """Holds the first step until the test releases it, then honours an abort."""

    preview = True

    def __init__(self) -> None:
        self.in_first_step = threading.Event()
        self.release = threading.Event()

    def run(
        self, plan: Plan, emit: Callable[[RunEvent], None], should_abort: Callable[[], bool]
    ) -> None:
        for index, step in enumerate(plan.steps):
            if should_abort():
                emit(RunEvent(kind=EventKind.ABORTED, message=f"Stopped before step {index + 1}."))
                return
            emit(RunEvent(kind=EventKind.STEP_STARTED, step=index, message=step.title))
            if index == 0:
                self.in_first_step.set()
                self.release.wait(timeout=10)
            emit(RunEvent(kind=EventKind.STEP_FINISHED, step=index, message=step.title))
        emit(RunEvent(kind=EventKind.FINISHED, message="done"))


def test_abort_stops_before_the_next_step() -> None:
    runner = BlockingRunner()

    async def start_and_abort(pilot: Pilot[None]) -> None:
        await pilot.click("#install")
        assert runner.in_first_step.wait(timeout=10)
        await pilot.pause()
        await pilot.click("#abort")
        await pilot.pause()
        assert isinstance(pilot.app.screen, ConfirmScreen)
        await pilot.click("#confirm")
        await pilot.pause()
        runner.release.set()

    async def check(app: InstallerApp, pilot: Pilot[None]) -> None:
        screen = app.screen
        assert isinstance(screen, ProgressScreen)
        assert screen.outcome is EventKind.ABORTED
        assert screen.states[0] == "done"
        assert set(screen.states[1:]) == {"pending"}
        await pilot.click("#close")
        await settle(pilot)

    app = make_app(runner=runner)
    run_app(app, ["#standard", "#continue", "#continue", start_and_abort], check)
    assert app.return_code == 1


class FailingRunner:
    preview = False

    def run(
        self, plan: Plan, emit: Callable[[RunEvent], None], should_abort: Callable[[], bool]
    ) -> None:
        emit(RunEvent(kind=EventKind.STEP_STARTED, step=0, message=plan.steps[0].title))
        raise RuntimeError("disk full")


def test_runner_errors_are_shown() -> None:
    async def check(app: InstallerApp, pilot: Pilot[None]) -> None:
        screen = app.screen
        assert isinstance(screen, ProgressScreen)
        assert screen.outcome is EventKind.FAILED
        assert "Unexpected error: disk full" in str(screen.query_one("#result").render())

    app = make_app(runner=FailingRunner())
    assert app.sub_title == ""
    # A real run asks for confirmation first.
    run_app(app, ["#standard", "#continue", "#continue", "#install", "#confirm"], check)
