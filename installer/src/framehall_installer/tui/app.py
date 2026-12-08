"""The Textual application: holds the state and moves between the screens.

Flow: welcome → system check → (custom: storage → network →) review →
progress. Escape goes back one step, F1 shows help, Ctrl+Q quits after a
confirmation.
"""

from __future__ import annotations

from dataclasses import replace
from typing import ClassVar

from textual.app import App
from textual.binding import Binding, BindingType
from textual.screen import ModalScreen

from framehall_installer.detect.report import SystemReport
from framehall_installer.plan.checks import (
    Finding,
    Measure,
    Ownership,
    Topic,
    check_settings,
    check_system,
)
from framehall_installer.plan.plan import Plan, build_plan
from framehall_installer.plan.runner import Runner
from framehall_installer.plan.settings import (
    DEVELOPMENT_CORE_IMAGE,
    InstallMode,
    InstallSettings,
    MetadataLocale,
    default_settings,
)
from framehall_installer.plan.state import InstallState
from framehall_installer.tui.screens import (
    ConfirmScreen,
    HelpScreen,
    InstallerScreen,
    MetadataScreen,
    NetworkScreen,
    ProgressScreen,
    ReviewScreen,
    StorageScreen,
    SystemScreen,
    WelcomeScreen,
    findings_for,
)


class InstallerApp(App[None]):
    CSS_PATH = "installer.tcss"
    TITLE = "FRAMEHALL Installer"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("f1", "help", "Help"),
        Binding("ctrl+q", "quit_installer", "Quit", priority=True),
    ]

    def __init__(
        self,
        *,
        report: SystemReport,
        measure: Measure,
        runner: Runner,
        core_image: str = DEVELOPMENT_CORE_IMAGE,
        resume: InstallState | None = None,
        ownership: Ownership | None = None,
        locale: MetadataLocale | None = None,
    ) -> None:
        super().__init__()
        self.locale = locale
        # A TMDB key typed on the metadata screen: only for this run's plan,
        # never saved with the settings.
        self.tmdb_key: str | None = None
        self.report = report
        self.measure = measure
        self.ownership = ownership
        self.runner = runner
        self.core_image = core_image
        # An interrupted installation that can continue with its saved settings.
        self.resume_state = resume
        self.resuming = False
        self.system_findings = check_system(report)
        self.settings = self._defaults(InstallMode.STANDARD)
        if runner.preview:
            self.sub_title = "Preview: changes nothing"

    def _defaults(self, mode: InstallMode) -> InstallSettings:
        return replace(
            default_settings(self.report, mode, locale=self.locale), core_image=self.core_image
        )

    def on_mount(self) -> None:
        self.push_screen(WelcomeScreen())

    # --- flow -----------------------------------------------------------------
    def begin(self, mode: InstallMode) -> None:
        self.settings = self._defaults(mode)
        self.push_screen(SystemScreen(in_flow=True))

    def resume_installation(self) -> None:
        """Continue the interrupted installation with its saved settings."""
        if self.resume_state is None:
            return
        self.resuming = True
        self.settings = self.resume_state.settings
        self.system_findings = check_system(self.report, resuming=True)
        self.push_screen(ReviewScreen())

    def after_system(self) -> None:
        if self.settings.mode is InstallMode.ADVANCED:
            self.push_screen(StorageScreen())
        else:
            self.push_screen(MetadataScreen())

    # --- state ------------------------------------------------------------------
    def settings_findings(self, topic: Topic | None = None) -> tuple[Finding, ...]:
        found = check_settings(
            self.settings,
            self.report,
            self.measure,
            resuming=self.resuming,
            ownership=self.ownership,
        )
        return found if topic is None else findings_for(found, topic)

    def all_findings(self) -> tuple[Finding, ...]:
        return (*self.system_findings, *self.settings_findings())

    def plan(self) -> Plan:
        return build_plan(self.settings, self.report, tmdb_key=self.tmdb_key)

    # --- actions ------------------------------------------------------------------
    def action_help(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        text = self.screen.HELP if isinstance(self.screen, InstallerScreen) else ""
        self.push_screen(HelpScreen(text))

    def action_quit_installer(self) -> None:
        screen = self.screen
        if isinstance(screen, ModalScreen):
            return
        if isinstance(screen, ProgressScreen) and screen.running:
            screen.action_abort()
            return
        if isinstance(screen, ProgressScreen):
            detail = "The installation has ended."
        else:
            detail = "Nothing has been changed on this server."

        def answered(confirmed: bool | None) -> None:
            if confirmed:
                self.exit(return_code=1)

        self.push_screen(
            ConfirmScreen("Quit the installer?", detail, confirm_label="Quit"), answered
        )


__all__ = [
    "InstallerApp",
    "MetadataScreen",
    "NetworkScreen",
    "ProgressScreen",
    "ReviewScreen",
    "StorageScreen",
    "SystemScreen",
    "WelcomeScreen",
]
