"""The root certificate's fingerprint, as the apps show it for comparison."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from framehall_installer.plan.certificate import (
    ROOT_CA_URL_PATH,
    file_fingerprint,
    fingerprint,
    root_ca_url,
)
from tests.helpers import ROOT_CA, ROOT_CA_FINGERPRINT


def test_the_fingerprint_is_the_sha256_of_the_der_certificate() -> None:
    assert fingerprint(ROOT_CA.read_text()) == ROOT_CA_FINGERPRINT
    # The first certificate counts, whatever surrounds it.
    assert fingerprint(f"junk\n{ROOT_CA.read_text()}{ROOT_CA.read_text()}") == ROOT_CA_FINGERPRINT


@pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")
def test_the_fingerprint_reads_like_openssl() -> None:
    output = subprocess.run(
        ["openssl", "x509", "-in", str(ROOT_CA), "-noout", "-fingerprint", "-sha256"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert output.strip().split("=", 1)[1] == fingerprint(ROOT_CA.read_text())


def test_no_or_unreadable_certificate_has_no_fingerprint(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no PEM certificate"):
        fingerprint("root certificate")
    assert file_fingerprint(str(tmp_path / "missing.crt")) is None
    broken = tmp_path / "broken.crt"
    broken.write_text("-----BEGIN CERTIFICATE-----\n!!!\n-----END CERTIFICATE-----\n")
    assert file_fingerprint(str(broken)) is None
    binary = tmp_path / "binary.crt"
    binary.write_bytes(b"\xff\xfe")
    assert file_fingerprint(str(binary)) is None
    assert file_fingerprint(str(ROOT_CA)) == ROOT_CA_FINGERPRINT


@pytest.mark.parametrize("url", ["https://framehall.lan/", "https://framehall.lan"])
def test_the_download_address_is_under_the_access_url(url: str) -> None:
    assert ROOT_CA_URL_PATH == "/.well-known/framehall/root-ca.crt"
    assert root_ca_url(url) == "https://framehall.lan/.well-known/framehall/root-ca.crt"
    assert root_ca_url("https://192.0.2.10:8443/") == (
        "https://192.0.2.10:8443/.well-known/framehall/root-ca.crt"
    )
