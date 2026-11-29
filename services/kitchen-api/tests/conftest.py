from collections.abc import AsyncIterator
from types import SimpleNamespace

import pytest
import pytest_asyncio
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import ASGITransport, AsyncClient
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.core.lifespan import lifespan
from app.infrastructure.database import models  # noqa: F401
from app.infrastructure.database.base import Base
from app.infrastructure.unit_of_work import UnitOfWork
from app.main import app
from app.modules.orders.schemas import RestaurantOrderResponse


@pytest.fixture(scope="session")
def jwt_key_files(tmp_path_factory):
    directory = tmp_path_factory.mktemp("jwt_keys")
    private_key = rsa.generate_private_key(
        public_exponent=65537, key_size=2048
    )
    private_path = directory / "private.pem"
    public_path = directory / "public.pem"
    private_path.write_bytes(
        private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    public_path.write_bytes(
        private_key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )
    return private_path, public_path


@pytest.fixture
def configured_jwt_keys(monkeypatch, jwt_key_files):
    private_path, public_path = jwt_key_files
    monkeypatch.setattr(settings, "JWT_PRIVATE_KEY_PATH", str(private_path))
    monkeypatch.setattr(settings, "JWT_PUBLIC_KEY_PATH", str(public_path))


class TestSettings(BaseSettings):
    test_database_url: str

    model_config = SettingsConfigDict(
        env_file=".env.test",
        env_file_encoding="utf-8",
        extra="ignore",
    )


test_settings = TestSettings()


def _assert_disposable_database() -> None:
    url = make_url(test_settings.test_database_url)
    if url.host not in {"localhost", "127.0.0.1"} or (
        url.database is None or "test" not in url.database
    ):
        raise RuntimeError(
            "TEST_DATABASE_URL must target a localhost disposable test database"
        )


@pytest_asyncio.fixture(scope="session")
async def test_engine() -> AsyncIterator[AsyncEngine]:
    _assert_disposable_database()
    engine = create_async_engine(
        test_settings.test_database_url,
        poolclass=NullPool,
    )

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    yield engine

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)

    await engine.dispose()


@pytest_asyncio.fixture
async def test_session_factory(
    test_engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )


@pytest_asyncio.fixture
async def uow(
    test_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[UnitOfWork]:
    async with UnitOfWork(test_session_factory) as unit_of_work:
        yield unit_of_work


@pytest_asyncio.fixture
async def protected_app_client(test_session_factory, configured_jwt_keys):
    def factory():
        return UnitOfWork(test_session_factory)

    class RestaurantGateway:
        def __init__(self):
            self.calls = []
            self.result = None

        async def create_order(self, command):
            self.calls.append(command)
            if isinstance(self.result, Exception):
                raise self.result
            return self.result or RestaurantOrderResponse(
                accepted=True,
                restaurant_order_id=f"restaurant-{command.order_id}",
            )

    restaurant = RestaurantGateway()
    async with lifespan(app):
        services = [
            app.state.authentication_service,
            app.state.cart_service,
            app.state.order_service,
            app.state.checkout_service,
            app.state.session_service,
        ]
        original_factories = [service.uow_factory for service in services]
        original_restaurant = app.state.order_service.restaurant_client
        for service in services:
            service.uow_factory = factory
        app.state.order_service.restaurant_client = restaurant
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://127.0.0.1:8000",
            ) as client:
                yield SimpleNamespace(
                    client=client,
                    factory=factory,
                    jwt=app.state.jwt_token_service,
                    restaurant=restaurant,
                    order_service=app.state.order_service,
                )
        finally:
            app.dependency_overrides.clear()
            for service, old_factory in zip(
                services, original_factories, strict=True
            ):
                service.uow_factory = old_factory
            app.state.order_service.restaurant_client = original_restaurant
