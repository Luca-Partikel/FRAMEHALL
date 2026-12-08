from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from framehall.config import Settings
from framehall.db.session import create_engine


async def test_errors_do_not_reveal_bound_parameters(settings: Settings) -> None:
    """Token hashes and user names must not reach logs through exception messages."""
    engine = create_engine(settings)
    secret = "do-not-log-this-value"
    try:
        async with engine.connect() as connection:
            with pytest.raises(IntegrityError) as excinfo:
                await connection.execute(
                    text(
                        "INSERT INTO users (id, username, role, password_hash) "
                        "VALUES (gen_random_uuid(), :name, 'user', 'x')"
                    ),
                    {"name": secret},
                )
    finally:
        await engine.dispose()
    message = str(excinfo.value)
    assert secret not in message
    assert "hidden due to hide_parameters" in message
