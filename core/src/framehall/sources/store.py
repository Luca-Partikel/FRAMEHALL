"""Provider registry state in PostgreSQL (``source_providers``)."""

from __future__ import annotations

from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from framehall.sources.errors import SecretStorageUnavailableError
from framehall.sources.registry import ProviderState
from framehall.sources.tables import SourceProvider


async def _load_all(db: AsyncSession) -> Mapping[str, ProviderState]:
    rows = await db.scalars(select(SourceProvider))
    return {
        row.provider_id: ProviderState(
            provider_id=row.provider_id,
            enabled=row.enabled,
            config=row.config,
            updated_at=row.updated_at,
        )
        for row in rows
    }


async def _save(db: AsyncSession, state: ProviderState) -> None:
    if state.has_secrets:
        raise SecretStorageUnavailableError(state.provider_id)
    values = {
        "enabled": state.enabled,
        "config": None if state.config is None else dict(state.config),
        "updated_at": state.updated_at,
    }
    statement = insert(SourceProvider).values(provider_id=state.provider_id, **values)
    statement = statement.on_conflict_do_update(
        index_elements=[SourceProvider.provider_id], set_=values
    )
    await db.execute(statement)


class PostgresProviderStateStore:
    """``ProviderStateStore`` on the ``source_providers`` table.

    Each call runs in its own transaction. Settings with secrets are refused
    until secrets are encrypted at rest (security review finding 3); no
    built-in provider has secret settings today.
    """

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def load_all(self) -> Mapping[str, ProviderState]:
        async with self._sessions() as db:
            return await _load_all(db)

    async def save(self, state: ProviderState) -> None:
        async with self._sessions() as db:
            await _save(db, state)
            await db.commit()


class SessionProviderStateStore:
    """``ProviderStateStore`` in the caller's session, which commits: the API
    saves a provider change and its audit record in one transaction."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def load_all(self) -> Mapping[str, ProviderState]:
        return await _load_all(self._db)

    async def save(self, state: ProviderState) -> None:
        await _save(self._db, state)
