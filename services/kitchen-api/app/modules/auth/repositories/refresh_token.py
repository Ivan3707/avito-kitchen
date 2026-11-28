from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select

from app.infrastructure.repositories.base import BaseRepository
from app.modules.auth.models.refresh_token import RefreshToken
from app.modules.auth.models.user_session import UserSession


@dataclass(frozen=True)
class RefreshTokenIdentity:
    token_id: UUID
    session_id: UUID
    user_id: UUID


class RefreshTokenRepository(BaseRepository[RefreshToken]):
    model = RefreshToken

    async def get_identity_by_hash(
        self, token_hash: str
    ) -> RefreshTokenIdentity | None:
        row = (
            await self.session.execute(
                select(
                    RefreshToken.id,
                    RefreshToken.session_id,
                    UserSession.user_id,
                )
                .join(UserSession, RefreshToken.session_id == UserSession.id)
                .where(RefreshToken.token_hash == token_hash)
            )
        ).one_or_none()
        return RefreshTokenIdentity(*row) if row is not None else None

    async def get_by_id_for_update(
        self, token_id: UUID
    ) -> RefreshToken | None:
        result = await self.session.execute(
            select(RefreshToken)
            .where(RefreshToken.id == token_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()
