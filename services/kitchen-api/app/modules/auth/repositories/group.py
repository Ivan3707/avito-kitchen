from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.repositories.refresh_token import RefreshTokenRepository
from app.modules.auth.repositories.user_action_token import (
    UserActionTokenRepository,
)
from app.modules.auth.repositories.user_session import UserSessionRepository


class AuthRepositories:
    def __init__(self, session: AsyncSession):
        self.user_action_tokens = UserActionTokenRepository(session)
        self.user_sessions = UserSessionRepository(session)
        self.refresh_tokens = RefreshTokenRepository(session)
