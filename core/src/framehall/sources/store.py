"""Provider registry state in PostgreSQL (``source_providers``)."""

from __future__ import annotations

from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from framehall.sources.errors import SecretStorageUnavailableError
from framehall.sources.registry import ProviderState
from framehall.sources.tables import SourceProvider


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

    async def save(self, state: ProviderState) -> None:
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
        async with self._sessions() as db:
            await db.execute(statement)
            await db.commit()
