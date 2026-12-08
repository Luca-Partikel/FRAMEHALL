from __future__ import annotations

import json
from pathlib import Path
from typing import ClassVar

import pytest

from framehall_installer.cli import main
from tests.helpers import SYSTEMS


def test_detect_replay_summary(capsys: pytest.CaptureFixture[str]) -> None:
    path = next(p for p in SYSTEMS if p.name == "debian-13-docker.json")
    assert main(["detect", "--replay", str(path)]) == 0
    out = capsys.readouterr().out
    assert "Debian GNU/Linux 13 (trixie)" in out
    assert "Engine 29.9.3" in out


def test_detect_replay_json(capsys: pytest.CaptureFixture[str]) -> None:
    path = next(p for p in SYSTEMS if p.name == "ubuntu-24.04-minimal.json")
    assert main(["detect", "--json", "--replay", str(path), "--port", "8096"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["schema_version"] == 1
    assert data["operating_system"]["version_id"] == "24.04"


def test_detect_this_machine_with_recording(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    recording = tmp_path / "this.json"
    assert main(["detect", "--record", str(recording)]) == 0
    captured = capsys.readouterr()
    assert "Review it before you share it" in captured.err
    assert json.loads(recording.read_text(encoding="utf-8"))["format"] == 1
    # Replaying the recording reproduces the same JSON report.
    assert main(["detect", "--json", "--replay", str(recording)]) == 0
    assert json.loads(capsys.readouterr().out)["schema_version"] == 1


def test_detect_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["detect", "--replay", str(tmp_path / "missing.json")]) == 1
    assert "cannot read recording" in capsys.readouterr().err
    assert main(["detect", "--port", "70000", "--replay", str(SYSTEMS[0])]) == 2
    with pytest.raises(SystemExit):
        main(["detect", "--record", "a", "--replay", "b"])


class _FakeApp:
    """Stands in for the Textual app: records how the CLI built it."""

    created: ClassVar[list[_FakeApp]] = []

    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs
        self.return_code = 0
        _FakeApp.created.append(self)

    def run(self) -> None:
        return None


@pytest.mark.parametrize(
    "argv",
    [
        ["install", "--replay", "{path}"],
        ["--replay", "{path}"],
    ],
)
def test_install_starts_the_interactive_installer(
    monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    import framehall_installer.tui.app as tui_app

    monkeypatch.setattr(tui_app, "InstallerApp", _FakeApp)
    _FakeApp.created.clear()
    path = next(p for p in SYSTEMS if p.name == "debian-12-docker.json")
    assert main([arg.format(path=path) for arg in argv] + ["--image", "example/core:1"]) == 0
    (app,) = _FakeApp.created
    assert app.kwargs["core_image"] == "example/core:1"
    runner = app.kwargs["runner"]
    assert getattr(runner, "preview", False) is True


def test_install_with_a_missing_recording(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["install", "--replay", str(tmp_path / "missing.json")]) == 1
    assert "cannot read recording" in capsys.readouterr().err
