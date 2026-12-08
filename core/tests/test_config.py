from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from framehall.config import Settings

DB_URL = "postgresql+asyncpg://framehall:s3cret-pw@db.internal:5432/framehall"


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "FRAMEHALL_DATABASE_URL",
        "FRAMEHALL_DATABASE_URL_FILE",
        "FRAMEHALL_REDIS_URL",
        "FRAMEHALL_REDIS_URL_FILE",
        "FRAMEHALL_DOWNLOADER_DB_PASSWORD",
        "FRAMEHALL_DOWNLOADER_DB_PASSWORD_FILE",
        "FRAMEHALL_SERVER_NAME",
        "FRAMEHALL_TRUSTED_PROXIES",
        "FRAMEHALL_ENVIRONMENT",
        "FRAMEHALL_COOKIE_SECURE",
        "FRAMEHALL_METADATA_PROVIDERS",
        "FRAMEHALL_TMDB_API_KEY",
        "FRAMEHALL_TMDB_API_KEY_FILE",
        "FRAMEHALL_METADATA_LANGUAGE",
        "FRAMEHALL_METADATA_COUNTRY",
    ):
        monkeypatch.delenv(name, raising=False)


def test_reads_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FRAMEHALL_DATABASE_URL", DB_URL)
    monkeypatch.setenv("FRAMEHALL_SERVER_NAME", "Living Room")
    monkeypatch.setenv("FRAMEHALL_TRUSTED_PROXIES", "10.0.0.1, 172.16.0.0/12")
    settings = Settings()
    assert settings.database_url.get_secret_value() == DB_URL
    assert settings.server_name == "Living Room"
    assert settings.trusted_proxies == ["10.0.0.1", "172.16.0.0/12"]


def test_database_url_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError, match="database_url"):
        Settings()


def test_secret_files(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    db_file = tmp_path / "db_url"
    db_file.write_text(DB_URL + "\n", encoding="utf-8")
    redis_file = tmp_path / "redis_url"
    redis_file.write_text("redis://:r3dis-pw@cache:6379/0", encoding="utf-8")
    monkeypatch.setenv("FRAMEHALL_DATABASE_URL_FILE", str(db_file))
    monkeypatch.setenv("FRAMEHALL_REDIS_URL_FILE", str(redis_file))
    settings = Settings()
    assert settings.database_url.get_secret_value() == DB_URL
    assert settings.redis_url.get_secret_value() == "redis://:r3dis-pw@cache:6379/0"


def test_value_and_file_together_is_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db_file = tmp_path / "db_url"
    db_file.write_text(DB_URL, encoding="utf-8")
    monkeypatch.setenv("FRAMEHALL_DATABASE_URL", DB_URL)
    monkeypatch.setenv("FRAMEHALL_DATABASE_URL_FILE", str(db_file))
    with pytest.raises(ValidationError, match="not both"):
        Settings()


def test_non_postgres_database_is_rejected() -> None:
    with pytest.raises(ValidationError, match="PostgreSQL"):
        Settings(database_url="sqlite+aiosqlite:///x.db")


def test_secrets_are_not_in_repr_or_redacted_output() -> None:
    settings = Settings(
        database_url=DB_URL,
        redis_url="redis://user:r3dis-pw@cache:6379/0",
    )
    assert "s3cret-pw" not in repr(settings)
    assert "r3dis-pw" not in repr(settings)
    dumped = json.dumps(settings.redacted())
    assert "s3cret-pw" not in dumped
    assert "r3dis-pw" not in dumped
    assert "db.internal" in dumped  # host stays visible for diagnostics
    assert settings.redacted()["redis_url"] == "redis://user:***@cache:6379/0"


def test_the_downloader_password_comes_from_a_file_and_stays_masked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    password_file = tmp_path / "downloader_db_password"
    password_file.write_text("d0wnl0ader-pw-0123456789\n", encoding="utf-8")
    monkeypatch.setenv("FRAMEHALL_DATABASE_URL", DB_URL)
    monkeypatch.setenv("FRAMEHALL_DOWNLOADER_DB_PASSWORD_FILE", str(password_file))
    settings = Settings()
    assert settings.downloader_db_password is not None
    assert settings.downloader_db_password.get_secret_value() == "d0wnl0ader-pw-0123456789"
    assert "d0wnl0ader-pw" not in repr(settings)
    redacted = settings.redacted()
    assert redacted["downloader_db_password"] == "***"
    assert "downloader_db_password_file" not in redacted
    assert "d0wnl0ader-pw" not in json.dumps(redacted)
    monkeypatch.delenv("FRAMEHALL_DOWNLOADER_DB_PASSWORD_FILE")
    assert Settings().redacted()["downloader_db_password"] is None


@pytest.mark.parametrize(
    "password", ["short-pw-123", "has a space in it 12345", "Grüße-1234567890ab"]
)
def test_a_downloader_password_must_be_long_printable_ascii(password: str) -> None:
    with pytest.raises(ValidationError, match="printable ASCII") as refused:
        Settings(database_url=DB_URL, downloader_db_password=password)
    assert all(password not in str(error["msg"]) for error in refused.value.errors())


@pytest.mark.parametrize(
    ("environment", "configured", "effective", "plain_http_opt_in"),
    [
        ("production", None, "always", False),
        ("production", "always", "always", False),
        ("production", "auto", "auto", True),
        ("production", "never", "never", True),
        ("development", None, "auto", False),
        ("test", None, "auto", False),
        ("development", "never", "never", False),
    ],
)
def test_cookie_secure_defaults_to_https_in_production(
    environment: str, configured: str | None, effective: str, plain_http_opt_in: bool
) -> None:
    settings = Settings.model_validate(
        {"database_url": DB_URL, "environment": environment, "cookie_secure": configured}
    )
    assert settings.effective_cookie_secure == effective
    assert settings.allows_plain_http_cookies is plain_http_opt_in
    assert settings.redacted()["cookie_secure"] == effective


def test_cookie_secure_is_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FRAMEHALL_DATABASE_URL", DB_URL)
    monkeypatch.setenv("FRAMEHALL_ENVIRONMENT", "production")
    monkeypatch.setenv("FRAMEHALL_COOKIE_SECURE", "auto")
    assert Settings().allows_plain_http_cookies is True


@pytest.mark.parametrize(
    "value",
    ["10.0.0.1", "10.0.0.1, 172.16.0.0/12", "fd00::/8, ::1", "*", ""],
)
def test_trusted_proxies_accept_addresses_and_networks(value: str) -> None:
    Settings.model_validate({"database_url": DB_URL, "trusted_proxies": value})


@pytest.mark.parametrize(
    "value",
    [
        "proxy.local",  # host names are not resolved
        "10.0.0.1/8",  # host bits set: Uvicorn would silently ignore it
        "*, 10.0.0.1",  # the wildcard only works on its own
        "10.0.0.300",
    ],
)
def test_trusted_proxies_reject_what_uvicorn_would_ignore(value: str) -> None:
    with pytest.raises(ValidationError, match="trusted_proxies"):
        Settings.model_validate({"database_url": DB_URL, "trusted_proxies": value})


@pytest.mark.parametrize("value", ["*", "0.0.0.0/0", "::/0", "10.0.0.1, ::/0"])
def test_production_refuses_proxies_that_trust_everyone(value: str) -> None:
    values = {"database_url": DB_URL, "trusted_proxies": value}
    Settings.model_validate(values)  # fine outside production
    with pytest.raises(ValidationError, match="reverse proxy"):
        Settings.model_validate({**values, "environment": "production"})


TMDB_KEY = "0123456789abcdef0123456789abcdef"


def test_metadata_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    defaults = Settings(database_url=DB_URL)
    assert defaults.metadata_providers == ["tmdb", "tvmaze"]
    # TMDB answers only with a key; TVmaze needs none.
    assert defaults.active_metadata_providers == ["tvmaze"]
    assert (defaults.metadata_language, defaults.metadata_country) == ("en", "US")

    key_file = tmp_path / "tmdb_api_key"
    key_file.write_text(f"{TMDB_KEY}\n", encoding="utf-8")
    monkeypatch.setenv("FRAMEHALL_DATABASE_URL", DB_URL)
    monkeypatch.setenv("FRAMEHALL_METADATA_PROVIDERS", " TVmaze , tmdb,tvmaze")
    monkeypatch.setenv("FRAMEHALL_TMDB_API_KEY_FILE", str(key_file))
    monkeypatch.setenv("FRAMEHALL_METADATA_LANGUAGE", "de-DE")
    monkeypatch.setenv("FRAMEHALL_METADATA_COUNTRY", "de")
    settings = Settings()
    assert settings.metadata_providers == ["tvmaze", "tmdb"]
    assert settings.active_metadata_providers == ["tvmaze", "tmdb"]
    assert settings.tmdb_api_key is not None
    assert settings.tmdb_api_key.get_secret_value() == TMDB_KEY
    assert (settings.metadata_language, settings.metadata_country) == ("de-DE", "DE")
    redacted = settings.redacted()
    assert redacted["tmdb_api_key"] == "***"
    assert "tmdb_api_key_file" not in redacted
    assert TMDB_KEY not in repr(settings)
    assert TMDB_KEY not in json.dumps(redacted, default=str)

    monkeypatch.setenv("FRAMEHALL_METADATA_PROVIDERS", "")
    assert Settings().active_metadata_providers == []


@pytest.mark.parametrize(
    "values",
    [
        {"metadata_providers": "tmdb,imdb"},
        {"tmdb_api_key": "not-a-key"},
        {"metadata_language": "deu"},
        {"metadata_language": "de_DE"},
        {"metadata_country": "DEU"},
    ],
)
def test_metadata_settings_are_checked(values: dict[str, str]) -> None:
    with pytest.raises(ValidationError) as raised:
        Settings.model_validate({"database_url": DB_URL, **values})
    # Neither what `framehall` prints (the messages) nor the whole error
    # repeats a refused value (Security MA-3).
    assert all("not-a-key" not in str(error["msg"]) for error in raised.value.errors())
    assert "not-a-key" not in str(raised.value)


def test_an_empty_tmdb_key_file_means_no_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    key_file = tmp_path / "tmdb_api_key"
    key_file.write_text("\n", encoding="utf-8")
    monkeypatch.setenv("FRAMEHALL_DATABASE_URL", DB_URL)
    monkeypatch.setenv("FRAMEHALL_TMDB_API_KEY_FILE", str(key_file))
    settings = Settings()
    assert settings.tmdb_api_key is None
    assert settings.active_metadata_providers == ["tvmaze"]
    assert settings.redacted()["tmdb_api_key"] is None
    monkeypatch.delenv("FRAMEHALL_TMDB_API_KEY_FILE")
    monkeypatch.setenv("FRAMEHALL_TMDB_API_KEY", "  ")
    assert Settings().tmdb_api_key is None


def test_a_tmdb_read_access_token_is_accepted() -> None:
    token = "eyJhbGciOiJIUzI1NiJ9.eyJhdWQiOiIwMTIzNDU2Nzg5In0.c2lnbmF0dXJlLXNpZ25hdHVyZQ"
    settings = Settings(database_url=DB_URL, tmdb_api_key=token)
    assert settings.active_metadata_providers == ["tmdb", "tvmaze"]
