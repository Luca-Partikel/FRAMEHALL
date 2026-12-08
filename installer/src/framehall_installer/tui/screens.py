"""The installer's screens. They render the app's state and collect choices;
every decision about the system lives in ``framehall_installer.plan``."""

from __future__ import annotations

import contextlib
import threading
from dataclasses import replace
from typing import TYPE_CHECKING, ClassVar, cast

from rich.console import Group
from rich.table import Table
from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import (
    Button,
    Checkbox,
    Footer,
    Header,
    Input,
    Label,
    Markdown,
    RadioButton,
    RadioSet,
    RichLog,
    Static,
)

from framehall_installer.detect.report import format_report
from framehall_installer.plan.checks import Finding, Severity, Topic, has_errors
from framehall_installer.plan.plan import Plan, StepKind
from framehall_installer.plan.runner import EventKind, RunEvent
from framehall_installer.plan.settings import (
    DEFAULT_FRONTEND_SUBNET,
    DEFAULT_GATEWAY_SUBNET,
    AccessMode,
    InstallMode,
    InstallSettings,
    TlsIssuer,
    metadata_country,
    normal_subnet,
)
from framehall_installer.plan.tmdb import TmdbKeyError, check_tmdb_key
from framehall_installer.tui import help as help_texts
from framehall_installer.tui.widgets import FindingsView, space_line, system_line

if TYPE_CHECKING:
    from framehall_installer.tui.app import InstallerApp


def _split(text: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in text.split(",") if item.strip())


def _port(text: str) -> int:
    try:
        return int(text.strip())
    except ValueError:
        return 0


class InstallerScreen(Screen[None]):
    """Common frame: header, footer, help text and the app's state."""

    HELP: ClassVar[str] = help_texts.WELCOME
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "back", "Back")]

    @property
    def installer(self) -> InstallerApp:
        return cast("InstallerApp", self.app)

    def action_back(self) -> None:
        self.app.pop_screen()


class WelcomeScreen(InstallerScreen):
    """Start: what this installer does, and the mode to run."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "app.quit_installer", "Quit", show=False)
    ]

    def compose(self) -> ComposeResult:
        app = self.installer
        report = app.report
        existing = report.existing_installation
        installed = existing is not None and existing.found
        yield Header()
        with VerticalScroll(classes="body"):
            yield Static("Welcome to FRAMEHALL", classes="title")
            yield Static(system_line(report), id="system-line")
            if app.runner.preview:
                yield Static(
                    "Preview version: it checks this server and shows the complete "
                    "installation plan, but changes nothing.",
                    classes="notice",
                )
            resume = app.resume_state
            if resume is not None:
                reason = f": {resume.message.rstrip('.')}." if resume.message else "."
                yield Static(
                    f"The installation into {resume.settings.data_root} did not finish{reason} "
                    "It can continue with the same settings.",
                    classes="problem",
                )
            elif installed and existing is not None:
                yield Static(
                    f"FRAMEHALL is already installed in {existing.data_root}. A new "
                    "installation never overwrites it: change it with update, repair or "
                    "uninstall.",
                    classes="problem",
                )
            with Vertical(id="modes"):
                if resume is not None:
                    yield Button("Continue the installation", id="resume", variant="primary")
                    yield Static(
                        "Review the saved plan, then run it again. Finished steps find "
                        "nothing left to do.",
                        classes="choice-help",
                    )
                yield Button(
                    "Install FRAMEHALL",
                    id="standard",
                    variant="default" if resume is not None else "primary",
                    disabled=installed,
                )
                yield Static(
                    "Recommended settings; HTTPS on every address of this server.",
                    classes="choice-help",
                )
                yield Button("Custom installation", id="advanced", disabled=installed)
                yield Static(
                    "Choose storage, network access and certificates yourself.",
                    classes="choice-help",
                )
                yield Button("Check this system", id="check")
                yield Static(
                    "Show what the installer found. Changes nothing.", classes="choice-help"
                )
            yield Static(
                "Update, backup, restore, rollback, repair, diagnose and uninstall run on the "
                "command line: sudo framehall-installer --help",
                classes="muted",
            )
        yield Footer()

    @on(Button.Pressed, "#resume")
    def resume(self) -> None:
        self.installer.resume_installation()

    @on(Button.Pressed, "#standard")
    def standard(self) -> None:
        self.installer.begin(InstallMode.STANDARD)

    @on(Button.Pressed, "#advanced")
    def advanced(self) -> None:
        self.installer.begin(InstallMode.ADVANCED)

    @on(Button.Pressed, "#check")
    def check(self) -> None:
        self.app.push_screen(SystemScreen(in_flow=False))


class SystemScreen(InstallerScreen):
    """What detection found, and the findings about the machine."""

    HELP = help_texts.SYSTEM

    def __init__(self, *, in_flow: bool) -> None:
        super().__init__()
        self.in_flow = in_flow

    def compose(self) -> ComposeResult:
        app = self.installer
        yield Header()
        with VerticalScroll(classes="body"):
            yield Static("System check", classes="title")
            yield Static(Text(format_report(app.report)), id="report", classes="panel")
            yield Static("Findings", classes="subtitle")
            findings = FindingsView(id="findings")
            findings.show(app.system_findings, empty="This system meets every requirement.")
            yield findings
        with Horizontal(classes="buttons"):
            yield Button("Back", id="back")
            if self.in_flow:
                yield Button("Continue", id="continue", variant="primary")
        yield Footer()

    @on(Button.Pressed, "#back")
    def back(self) -> None:
        self.action_back()

    @on(Button.Pressed, "#continue")
    def proceed(self) -> None:
        self.installer.after_system()


class StorageScreen(InstallerScreen):
    """Data directory and an optional separate media directory."""

    HELP = help_texts.STORAGE

    def compose(self) -> ComposeResult:
        settings = self.installer.settings
        yield Header()
        with VerticalScroll(classes="body"):
            yield Static("Storage", classes="title")
            yield Label("Data directory")
            yield Input(compact=True, value=settings.data_root, id="data-root")
            yield Static(id="data-root-space", classes="field-help")
            yield Label("Media directory (optional, an existing directory)")
            yield Input(
                compact=True,
                value=settings.media_root or "",
                placeholder=settings.effective_media_root,
                id="media-root",
            )
            yield Static(id="media-root-space", classes="field-help")
            yield Static("Findings", classes="subtitle")
            yield FindingsView(id="findings")
        with Horizontal(classes="buttons"):
            yield Button("Back", id="back")
            yield Button("Continue", id="continue", variant="primary")
        yield Footer()

    def on_mount(self) -> None:
        self.refresh_findings()

    @on(Input.Changed)
    def changed(self) -> None:
        media = self.query_one("#media-root", Input).value.strip()
        data_root = self.query_one("#data-root", Input).value.strip()
        self.installer.settings = replace(
            self.installer.settings, data_root=data_root, media_root=media or None
        )
        self.query_one(
            "#media-root", Input
        ).placeholder = self.installer.settings.effective_media_root
        self.refresh_findings()

    def refresh_findings(self) -> None:
        app = self.installer
        settings = app.settings
        self.query_one("#data-root-space", Static).update(
            space_line(app.measure(settings.data_root), settings.data_root)
            if settings.data_root.startswith("/")
            else ""
        )
        media_space = ""
        if settings.media_root and settings.media_root.startswith("/"):
            media_space = space_line(app.measure(settings.media_root), settings.media_root)
        self.query_one("#media-root-space", Static).update(media_space)
        findings = app.settings_findings(Topic.STORAGE)
        self.query_one("#findings", FindingsView).show(findings)
        self.query_one("#continue", Button).disabled = has_errors(findings)

    @on(Button.Pressed, "#back")
    def back(self) -> None:
        self.action_back()

    @on(Button.Pressed, "#continue")
    def proceed(self) -> None:
        self.app.push_screen(NetworkScreen())


class NetworkScreen(InstallerScreen):
    """Access mode, addresses, certificates and ports."""

    HELP = help_texts.NETWORK

    def compose(self) -> ComposeResult:
        settings = self.installer.settings
        https = settings.access is AccessMode.HTTPS
        yield Header()
        with VerticalScroll(classes="body"):
            yield Static("Network access", classes="title")
            with RadioSet(id="access", compact=True):
                yield RadioButton(
                    "HTTPS through FRAMEHALL's Caddy (recommended)", value=https, id="https"
                )
                yield RadioButton(
                    "Direct port: behind your own reverse proxy, or plain HTTP",
                    value=not https,
                    id="direct",
                )
            with Vertical(id="https-options"):
                yield Label("Host names and IP addresses of this server (comma-separated)")
                yield Input(
                    compact=True, value=", ".join(settings.site_addresses), id="site-addresses"
                )
                yield Label("Certificates")
                with RadioSet(id="issuer", compact=True):
                    yield RadioButton(
                        "FRAMEHALL's own certificate authority (local network)",
                        value=settings.tls_issuer is TlsIssuer.INTERNAL,
                        id="internal",
                    )
                    yield RadioButton(
                        "Public certificate (domain reachable from the internet)",
                        value=settings.tls_issuer is TlsIssuer.ACME,
                        id="acme",
                    )
                yield Label("Certificate for access by IP address")
                yield Input(
                    compact=True, value=settings.effective_tls_default_name, id="default-name"
                )
                with Horizontal(classes="ports"):
                    yield Label("HTTP port")
                    yield Input(
                        compact=True, value=str(settings.http_port), id="http-port", type="integer"
                    )
                    yield Label("HTTPS port")
                    yield Input(
                        compact=True,
                        value=str(settings.https_port),
                        id="https-port",
                        type="integer",
                    )
            with Vertical(id="direct-options"):
                with Horizontal(classes="ports"):
                    yield Label("Listen address")
                    yield Input(compact=True, value=settings.core_bind, id="core-bind")
                    yield Label("Port")
                    yield Input(
                        compact=True, value=str(settings.core_port), id="core-port", type="integer"
                    )
                yield Label("Addresses of your reverse proxy (comma-separated)")
                yield Input(
                    compact=True, value=", ".join(settings.trusted_proxies), id="trusted-proxies"
                )
                yield Checkbox(
                    "Allow logins over plain HTTP (unencrypted)",
                    compact=True,
                    value=settings.allow_plain_http,
                    id="plain-http",
                )
            yield Label("FRAMEHALL's internal networks (change only if in use here)")
            with Horizontal(classes="ports subnets"):
                yield Label("Caddy and Core")
                yield Input(compact=True, value=settings.frontend_subnet, id="frontend-subnet")
                yield Label("Downloader and gateway")
                yield Input(compact=True, value=settings.gateway_subnet, id="gateway-subnet")
            yield Static("Findings", classes="subtitle")
            yield FindingsView(id="findings")
        with Horizontal(classes="buttons"):
            yield Button("Back", id="back")
            yield Button("Continue", id="continue", variant="primary")
        yield Footer()

    def on_mount(self) -> None:
        self.refresh_view()

    @on(RadioSet.Changed)
    @on(Input.Changed)
    @on(Checkbox.Changed)
    def changed(self) -> None:
        access = (
            AccessMode.HTTPS if self.query_one("#https", RadioButton).value else AccessMode.DIRECT
        )
        issuer = (
            TlsIssuer.ACME if self.query_one("#acme", RadioButton).value else TlsIssuer.INTERNAL
        )
        default_name = self.query_one("#default-name", Input).value.strip()
        self.installer.settings = replace(
            self.installer.settings,
            access=access,
            site_addresses=_split(self.query_one("#site-addresses", Input).value),
            tls_issuer=issuer,
            tls_default_name=default_name or None,
            http_port=_port(self.query_one("#http-port", Input).value),
            https_port=_port(self.query_one("#https-port", Input).value),
            core_bind=self.query_one("#core-bind", Input).value.strip(),
            core_port=_port(self.query_one("#core-port", Input).value),
            trusted_proxies=_split(self.query_one("#trusted-proxies", Input).value),
            allow_plain_http=self.query_one("#plain-http", Checkbox).value,
            frontend_subnet=normal_subnet(self.query_one("#frontend-subnet", Input).value),
            gateway_subnet=normal_subnet(self.query_one("#gateway-subnet", Input).value),
        )
        self.refresh_view()

    def refresh_view(self) -> None:
        settings = self.installer.settings
        https = settings.access is AccessMode.HTTPS
        self.query_one("#https-options").display = https
        self.query_one("#direct-options").display = not https
        findings = self.installer.settings_findings(Topic.NETWORK)
        self.query_one("#findings", FindingsView).show(findings)
        self.query_one("#continue", Button).disabled = has_errors(findings)

    @on(Button.Pressed, "#back")
    def back(self) -> None:
        self.action_back()

    @on(Button.Pressed, "#continue")
    def proceed(self) -> None:
        self.app.push_screen(MetadataScreen())


class MetadataScreen(InstallerScreen):
    """The optional TMDB key, and the language and country of the details."""

    HELP = help_texts.METADATA

    def compose(self) -> ComposeResult:
        app = self.installer
        settings = app.settings
        yield Header()
        with VerticalScroll(classes="body"):
            yield Static("Movie and show details", classes="title")
            yield Static(
                "Titles, descriptions, cast and covers come from TVmaze (shows, no key "
                "needed) and TMDB (movies and shows). TMDB needs a key, free with an account "
                "at themoviedb.org under Settings, API.",
                classes="field-help",
            )
            yield Label("TMDB API read access token (optional, starts with eyJ)")
            yield Input(
                compact=True,
                password=True,
                value=app.tmdb_key or "",
                placeholder="leave empty to add it later",
                id="tmdb-key",
            )
            with Horizontal(classes="ports"):
                yield Label("Language")
                yield Input(compact=True, value=settings.metadata_language, id="language")
                yield Label("Country for age ratings")
                yield Input(compact=True, value=settings.metadata_country, id="country")
            yield Static("Findings", classes="subtitle")
            yield FindingsView(id="findings")
        with Horizontal(classes="buttons"):
            yield Button("Back", id="back")
            yield Button("Continue", id="continue", variant="primary")
        yield Footer()

    def on_mount(self) -> None:
        self.refresh_findings()

    @on(Input.Changed)
    def changed(self) -> None:
        app = self.installer
        country = self.query_one("#country", Input).value.strip()
        # A wrong value stays as typed: the findings say what is wrong with it.
        with contextlib.suppress(ValueError):
            country = metadata_country(country)
        app.settings = replace(
            app.settings,
            metadata_language=self.query_one("#language", Input).value.strip(),
            metadata_country=country,
        )
        app.tmdb_key = self.query_one("#tmdb-key", Input).value.strip() or None
        self.refresh_findings()

    def refresh_findings(self) -> None:
        app = self.installer
        findings = app.settings_findings(Topic.METADATA)
        if app.tmdb_key is not None:
            try:
                check_tmdb_key(app.tmdb_key)
            except TmdbKeyError as exc:
                findings = (
                    Finding(
                        severity=Severity.ERROR,
                        topic=Topic.METADATA,
                        message=f"The TMDB key: {exc}.",
                        hint="Copy it again from themoviedb.org, or leave the field empty.",
                    ),
                    *findings,
                )
        self.query_one("#findings", FindingsView).show(
            findings, empty="TMDB: " + ("key given." if app.tmdb_key else "no key, shows only.")
        )
        self.query_one("#continue", Button).disabled = has_errors(findings)

    @on(Button.Pressed, "#back")
    def back(self) -> None:
        self.action_back()

    @on(Button.Pressed, "#continue")
    def proceed(self) -> None:
        self.app.push_screen(ReviewScreen())


def settings_summary(settings: InstallSettings, *, tmdb_key: bool = False) -> Text:
    rows: list[tuple[str, str]] = [
        ("Installation", settings.mode.value),
        ("Data directory", settings.data_root),
        ("Media directory", settings.effective_media_root),
    ]
    if settings.access is AccessMode.HTTPS:
        issuer = (
            "FRAMEHALL's own certificate authority"
            if settings.tls_issuer is TlsIssuer.INTERNAL
            else "public certificate (ACME)"
        )
        rows += [
            ("Access", f"HTTPS on port {settings.https_port}, HTTP {settings.http_port} redirects"),
            ("Addresses", ", ".join(settings.site_addresses) or "(none)"),
            ("Certificates", issuer),
        ]
    else:
        transport = "plain HTTP allowed" if settings.allow_plain_http else "behind your proxy"
        rows += [
            ("Access", f"direct port {settings.core_bind}:{settings.core_port}, {transport}"),
            ("Proxy addresses", ", ".join(settings.trusted_proxies) or "(none)"),
        ]
    rows.append(
        (
            "Details",
            f"{settings.metadata_language}, age ratings {settings.metadata_country}, "
            + ("TMDB key given" if tmdb_key else "no TMDB key (shows only, from TVmaze)"),
        )
    )
    if settings.frontend_subnet != DEFAULT_FRONTEND_SUBNET:
        rows.append(("Caddy-Core network", settings.frontend_subnet))
    if settings.gateway_subnet != DEFAULT_GATEWAY_SUBNET:
        rows.append(("Downloader network", settings.gateway_subnet))
    rows.append(("Core image", settings.core_image))
    width = max(len(label) for label, _ in rows)
    text = Text()
    for index, (label, value) in enumerate(rows):
        if index:
            text.append("\n")
        text.append(f"{label:<{width}}  ", style="bold")
        text.append(value)
    return text


def plan_table(plan: Plan) -> Table:
    """Numbered steps with their details indented below the title."""
    table = Table.grid(padding=(0, 1))
    table.add_column(justify="right")
    table.add_column(ratio=1)
    for index, step in enumerate(plan.steps, start=1):
        details = Table.grid(padding=(0, 1))
        details.add_column(width=1)
        details.add_column(ratio=1)
        for detail in step.details:
            details.add_row("-", detail)
        table.add_row(
            Text(f"{index}.", style="bold"), Group(Text(step.title, style="bold"), details)
        )
    return table


def install_summary(plan: Plan) -> str:
    """What a real run changes, for the confirmation dialog."""
    settings = plan.settings
    kinds = {step.kind for step in plan.steps}
    changes = []
    if StepKind.INSTALL_DOCKER in kinds:
        changes.append("installs Docker from Docker's APT repository")
    changes.append(f"creates what is missing in {settings.data_root}")
    ports = ", ".join(str(port) for port in settings.required_ports)
    changes.append(f"starts FRAMEHALL's containers on port{'s' if ',' in ports else ''} {ports}")
    return (
        "The installer " + ", ".join(changes) + ". The log is "
        "/var/log/framehall-installer.log; an interrupted run can continue later."
    )


class ReviewScreen(InstallerScreen):
    """The complete plan before anything happens."""

    HELP = help_texts.REVIEW

    def compose(self) -> ComposeResult:
        app = self.installer
        plan = app.plan()
        findings = app.all_findings()
        blocked = has_errors(findings)
        yield Header()
        with VerticalScroll(classes="body"):
            yield Static("Review the plan", classes="title")
            yield Static(
                settings_summary(app.settings, tmdb_key=app.tmdb_key is not None),
                id="summary",
                classes="panel",
            )
            yield Static("Findings", classes="subtitle")
            view = FindingsView(id="findings")
            view.show(findings)
            yield view
            yield Static("Steps", classes="subtitle")
            yield Static(plan_table(plan), id="steps")
            yield Static("Settings file config/compose/.env", classes="subtitle")
            yield Static(Text(plan.env_file.rstrip("\n")), id="env", classes="panel")
        with Horizontal(classes="buttons"):
            yield Button("Back", id="back")
            label = "Run preview" if app.runner.preview else "Install"
            yield Button(label, id="install", variant="success", disabled=blocked)
        yield Footer()

    @on(Button.Pressed, "#back")
    def back(self) -> None:
        self.action_back()

    @on(Button.Pressed, "#install")
    def install(self) -> None:
        plan = self.installer.plan()
        if self.installer.runner.preview:
            self.app.push_screen(ProgressScreen(plan))
            return

        def answered(confirmed: bool | None) -> None:
            if confirmed:
                self.app.push_screen(ProgressScreen(plan))

        self.app.push_screen(
            ConfirmScreen(
                "Install FRAMEHALL now?",
                install_summary(plan),
                confirm_label="Install",
            ),
            answered,
        )


class ProgressScreen(InstallerScreen):
    """Runs the plan with the app's runner and shows a live log."""

    HELP = help_texts.PROGRESS
    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "abort", "Abort")]

    def __init__(self, plan: Plan) -> None:
        super().__init__()
        self.plan = plan
        self.states = ["pending"] * len(plan.steps)
        self.abort_requested = threading.Event()
        self.running = False
        self.outcome: EventKind | None = None

    def compose(self) -> ComposeResult:
        app = self.installer
        if app.runner.preview:
            title = "Preview of the installation"
        else:
            title = "Continuing the installation" if app.resuming else "Installing"
        yield Header()
        with Vertical(classes="body"):
            yield Static(title, classes="title")
            yield Static(id="step-list")
            yield RichLog(id="log", wrap=True, markup=False, highlight=False)
            yield Static(id="result", classes="panel")
        with Horizontal(classes="buttons"):
            yield Button("Abort", id="abort", variant="error")
            yield Button("Close", id="close", variant="primary", disabled=True)
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#result").display = False
        self.render_steps()
        self.running = True
        self.run_plan()

    @work(thread=True, exclusive=True, group="runner")
    def run_plan(self) -> None:
        def emit(event: RunEvent) -> None:
            self.app.call_from_thread(self.handle_event, event)

        try:
            self.installer.runner.run(self.plan, emit, self.abort_requested.is_set)
        except Exception as exc:  # shown to the administrator, never hidden
            emit(RunEvent(kind=EventKind.FAILED, message=f"Unexpected error: {exc}"))

    def handle_event(self, event: RunEvent) -> None:
        log = self.query_one("#log", RichLog)
        if event.kind is EventKind.STEP_STARTED and event.step is not None:
            self.states[event.step] = "running"
            log.write(f"==> {event.step + 1}. {event.message}")
        elif event.kind is EventKind.STEP_FINISHED and event.step is not None:
            self.states[event.step] = "done"
        elif event.kind is EventKind.LOG:
            log.write(f"    {event.message}")
        else:
            self.finish(event)
        self.render_steps()

    def render_steps(self) -> None:
        marks = {"pending": ("○", "dim"), "running": ("▶", "bold cyan"), "done": ("✓", "green")}
        text = Text()
        for index, (step, state) in enumerate(zip(self.plan.steps, self.states, strict=True)):
            if index:
                text.append("\n")
            mark, style = marks[state]
            text.append(f"{mark} ", style=style)
            text.append(f"{index + 1}. {step.title}")
        self.query_one("#step-list", Static).update(text)

    def finish(self, event: RunEvent) -> None:
        self.running = False
        self.outcome = event.kind
        self.query_one("#log", RichLog).write(event.message)
        result = Text()
        if event.kind is EventKind.FINISHED and event.outcome is not None:
            outcome = event.outcome
            result.append(event.message, style="bold green")
            result.append("\nOpen FRAMEHALL at:")
            for url in outcome.access_urls:
                result.append(f"\n  {url}")
            if outcome.setup_token:
                result.append("\nSetup token: ")
                result.append(outcome.setup_token, style="bold")
                result.append(
                    "\n  Enter it on the setup page to create the first administrator. "
                    f"It works once; until then it is also in {outcome.setup_token_file}."
                )
            for note in outcome.notes:
                result.append(f"\n{note}", style="dim")
        elif event.kind is EventKind.FINISHED:
            result.append(event.message, style="bold green")
            result.append("\nAfter a real installation FRAMEHALL is reachable at:")
            for url in self.plan.access_urls:
                result.append(f"\n  {url}")
            if self.plan.certificate_path:
                result.append(
                    f"\nTrust this root certificate on each device: {self.plan.certificate_path}"
                )
        else:
            style = "bold yellow" if event.kind is EventKind.ABORTED else "bold red"
            result.append(event.message, style=style)
        panel = self.query_one("#result", Static)
        panel.update(result)
        panel.display = True
        # The panel takes room from the log: keep its last lines in view once
        # the new layout is in place.
        log = self.query_one("#log", RichLog)
        self.call_after_refresh(log.scroll_end, animate=False)
        self.query_one("#abort", Button).disabled = True
        close = self.query_one("#close", Button)
        close.disabled = False
        close.focus()

    def action_abort(self) -> None:
        if not self.running:
            self.app.pop_screen()
            return

        def answered(confirmed: bool | None) -> None:
            if confirmed:
                self.abort_requested.set()
                self.query_one("#abort", Button).disabled = True
                self.query_one("#log", RichLog).write(
                    "Abort requested: stopping before the next step."
                )

        self.app.push_screen(
            ConfirmScreen(
                "Abort the installation?",
                "The current step finishes, then the installer stops.",
                confirm_label="Abort",
            ),
            answered,
        )

    @on(Button.Pressed, "#abort")
    def abort_pressed(self) -> None:
        self.action_abort()

    @on(Button.Pressed, "#close")
    def close(self) -> None:
        self.app.exit(return_code=0 if self.outcome is EventKind.FINISHED else 1)


class ConfirmScreen(ModalScreen[bool]):
    """A yes/no question."""

    BINDINGS: ClassVar[list[BindingType]] = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, question: str, detail: str, *, confirm_label: str) -> None:
        super().__init__()
        self.question = question
        self.detail = detail
        self.confirm_label = confirm_label

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Static(self.question, classes="title")
            yield Static(self.detail)
            with Horizontal(classes="buttons"):
                yield Button("Cancel", id="cancel", variant="primary")
                yield Button(self.confirm_label, id="confirm", variant="error")

    @on(Button.Pressed, "#confirm")
    def confirm(self) -> None:
        self.dismiss(True)

    @on(Button.Pressed, "#cancel")
    def action_cancel(self) -> None:
        self.dismiss(False)


class HelpScreen(ModalScreen[None]):
    """Help for the screen underneath."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "close", "Close"),
        Binding("f1", "close", "Close"),
    ]

    def __init__(self, text: str) -> None:
        super().__init__()
        self.text = text

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog help"):
            with VerticalScroll():
                yield Markdown(help_texts.with_keys(self.text))
            with Horizontal(classes="buttons"):
                yield Button("Close", id="close", variant="primary")

    @on(Button.Pressed, "#close")
    def action_close(self) -> None:
        self.dismiss(None)


def findings_for(findings: tuple[Finding, ...], topic: Topic) -> tuple[Finding, ...]:
    return tuple(finding for finding in findings if finding.topic is topic)
