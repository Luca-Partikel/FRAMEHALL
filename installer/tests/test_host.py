from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from framehall_installer.detect import collect_system_report, to_jsonable
from framehall_installer.detect.host import (
    LocalHost,
    RecordingFormatError,
    RecordingHost,
    ReplayHost,
)
from tests.helpers import system_recording


def test_local_host_reads_without_changing_anything(tmp_path: Path) -> None:
    (tmp_path / "file.txt").write_text("content\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "link").symlink_to("file.txt")
    host = LocalHost()
    assert host.read_text(str(tmp_path / "file.txt")) == "content\n"
    assert host.read_text(str(tmp_path / "missing")) is None
    assert host.list_dir(str(tmp_path)) == ["file.txt", "link", "sub"]
    assert host.list_dir(str(tmp_path / "missing")) is None
    assert host.read_link(str(tmp_path / "link")) == "file.txt"
    assert host.read_link(str(tmp_path / "file.txt")) is None
    assert host.exists(str(tmp_path / "sub"))
    assert not host.exists(str(tmp_path / "missing"))
    usage = host.disk_usage(str(tmp_path))
    assert usage is not None
    assert usage.total_bytes > 0
    assert host.disk_usage(str(tmp_path / "missing")) is None
    assert host.effective_uid() == os.geteuid()


def test_local_host_commands() -> None:
    host = LocalHost(timeout=1)
    result = host.run(["sh", "-c", "echo out; echo err >&2; exit 3"])
    assert result is not None
    assert (result.returncode, result.stdout, result.stderr) == (3, "out\n", "err\n")
    assert host.run(["framehall-no-such-command"]) is None
    slow = host.run(["sleep", "5"])
    assert slow is not None
    assert slow.returncode == 124
    assert "timed out" in slow.stderr
    locale = host.run(["sh", "-c", "echo $LC_ALL"])
    assert locale is not None
    assert locale.stdout.strip() == "C.UTF-8"


def test_record_and_replay_give_the_same_report(tmp_path: Path) -> None:
    source = ReplayHost(system_recording("debian-13-docker.json"))
    recorder = RecordingHost(source)
    original = collect_system_report(recorder)
    path = tmp_path / "recording.json"
    recorder.save(path, description="round trip")
    replayed_host = ReplayHost.load(path)
    replayed = collect_system_report(replayed_host)
    assert replayed_host.misses == []
    assert replayed_host.description == "round trip"
    assert to_jsonable(replayed) == to_jsonable(original)


def test_replay_rejects_unknown_formats(tmp_path: Path) -> None:
    with pytest.raises(RecordingFormatError):
        ReplayHost({"format": 99})
    path = tmp_path / "list.json"
    path.write_text(json.dumps([1, 2]), encoding="utf-8")
    with pytest.raises(RecordingFormatError):
        ReplayHost.load(path)


def test_replay_reports_misses() -> None:
    host = ReplayHost({"format": 1})
    assert host.read_text("/etc/os-release") is None
    assert host.run(["uname"]) is None
    assert host.misses == ["file: /etc/os-release", 'command: ["uname"]']
