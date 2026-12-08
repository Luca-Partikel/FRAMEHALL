"""Failure classification and the retry policy (WP-S5)."""

from __future__ import annotations

import errno
from datetime import timedelta

import pytest

from framehall.sources.downloads import DownloadFailure, RetryPolicy, classify
from framehall.sources.errors import (
    DownloadAbortedError,
    DownloadNotPermittedError,
    ItemNotFoundError,
    ItemUnavailableError,
    ProviderDisabledError,
    ProviderNotReadyError,
    UrlRejectedError,
    UrlRejection,
)
from framehall.sources.http import FetchError, FetchFailure
from framehall.sources.paths import PathRejectedError, PathRejection


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (FetchError(FetchFailure.CONNECTION), ("fetch_failed", "connection_failed", True)),
        (FetchError(FetchFailure.TIMEOUT), ("fetch_failed", "timeout", True)),
        (FetchError(FetchFailure.HTTP_STATUS, status=503), ("fetch_failed", "http_503", True)),
        (FetchError(FetchFailure.HTTP_STATUS, status=429), ("fetch_failed", "http_429", True)),
        (FetchError(FetchFailure.HTTP_STATUS, status=404), ("fetch_failed", "http_404", False)),
        (FetchError(FetchFailure.HTTP_STATUS, status=403), ("fetch_failed", "http_403", False)),
        (FetchError(FetchFailure.HTTP_STATUS), ("fetch_failed", "http_status", False)),
        (FetchError(FetchFailure.TOO_LARGE), ("fetch_failed", "too_large", False)),
        (FetchError(FetchFailure.NOT_MEDIA), ("fetch_failed", "not_media", False)),
        (FetchError(FetchFailure.PROTOCOL), ("fetch_failed", "protocol_error", False)),
        (DownloadAbortedError("too_slow"), ("download_aborted", "too_slow", True)),
        (DownloadAbortedError("time_limit"), ("download_aborted", "time_limit", False)),
        (ProviderNotReadyError("no_film_list"), ("provider_not_ready", "no_film_list", True)),
        (
            UrlRejectedError(UrlRejection.ADDRESS_NOT_ALLOWED),
            ("url_rejected", "address_not_allowed", False),
        ),
        (ItemUnavailableError("geo_blocked"), ("item_unavailable", "geo_blocked", False)),
        (ItemUnavailableError("sign_in_required"), ("item_unavailable", "sign_in_required", False)),
        (
            PathRejectedError(PathRejection.ALREADY_EXISTS),
            ("path_rejected", "already_exists", False),
        ),
        (
            DownloadNotPermittedError("no_rights_basis"),
            ("download_not_permitted", "no_rights_basis", False),
        ),
        (ItemNotFoundError(), ("item_not_found", None, False)),
        (ProviderDisabledError("youtube"), ("provider_disabled", None, False)),
        (OSError(errno.ENOSPC, "No space left"), ("storage_full", None, False)),
        (OSError(errno.EDQUOT, "Quota"), ("storage_full", None, False)),
        (OSError(errno.EACCES, "Denied"), ("storage_not_writable", None, False)),
        (OSError(errno.EROFS, "Read-only"), ("storage_not_writable", None, False)),
        (OSError(errno.EIO, "I/O"), ("io_error", "eio", True)),
        (OSError("no errno"), ("io_error", "unknown", True)),
        (ValueError("bug"), ("internal_error", "ValueError", False)),
    ],
)
def test_classify(error: BaseException, expected: tuple[str, str | None, bool]) -> None:
    assert classify(error) == DownloadFailure(*expected)


def test_classified_failures_carry_no_message_text() -> None:
    failure = classify(ValueError("https://secret.example/token=abc"))
    assert "secret" not in repr(failure)


def test_backoff_doubles_up_to_the_ceiling() -> None:
    policy = RetryPolicy(
        base_delay=timedelta(seconds=30), max_delay=timedelta(minutes=10), jitter=0.0
    )
    delays = [policy.delay(failures, lambda: 0.5).total_seconds() for failures in range(1, 8)]
    assert delays == [30, 60, 120, 240, 480, 600, 600]
    assert policy.delay(10_000, lambda: 0.5) == timedelta(minutes=10)


def test_jitter_stays_within_its_fraction_and_the_ceiling() -> None:
    policy = RetryPolicy(base_delay=timedelta(seconds=100), jitter=0.2)
    assert policy.delay(1, lambda: 0.0) == timedelta(seconds=80)
    assert policy.delay(1, lambda: 0.5) == timedelta(seconds=100)
    assert policy.delay(1, lambda: 0.999).total_seconds() == pytest.approx(119.96)
    capped = RetryPolicy(base_delay=timedelta(seconds=60), max_delay=timedelta(seconds=60))
    assert capped.delay(1, lambda: 0.999) == timedelta(seconds=60)


def test_gives_up_after_max_attempts() -> None:
    policy = RetryPolicy(max_attempts=2)
    assert not policy.gives_up(1)
    assert policy.gives_up(2)


@pytest.mark.parametrize(
    "changes",
    [
        {"max_attempts": 0},
        {"max_attempts": 101},
        {"base_delay": timedelta(0)},
        {"base_delay": timedelta(hours=2), "max_delay": timedelta(hours=1)},
        {"multiplier": 0.5},
        {"multiplier": float("nan")},
        {"jitter": 1.0},
        {"jitter": -0.1},
    ],
)
def test_invalid_policies_are_refused(changes: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="must"):
        RetryPolicy(**changes)  # type: ignore[arg-type]


def test_delay_needs_a_failure() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        RetryPolicy().delay(0, lambda: 0.5)
