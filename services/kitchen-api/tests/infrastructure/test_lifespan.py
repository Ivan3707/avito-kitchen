from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from app.core import lifespan as lifespan_module
from app.core.config import settings
from app.main import app
from app.modules.auth.errors import JwtKeyConfigurationError

pytestmark = pytest.mark.unit


def test_lifespan_reuses_and_closes_http_client(
    monkeypatch, configured_jwt_keys
):
    dispose = AsyncMock()
    monkeypatch.setattr(
        lifespan_module, "engine", SimpleNamespace(dispose=dispose)
    )
    with TestClient(app):
        assert app.state.jwt_token_service is not None
        assert (
            app.state.login_service.jwt_token_service
            is app.state.jwt_token_service
        )
        assert app.state.login_service.dummy_password_hash
        assert (
            app.state.session_service.jwt_token_service
            is app.state.jwt_token_service
        )
        client = app.state.order_service.restaurant_client.client
        assert not client.is_closed
        assert (
            app.state.checkout_service.order_service is app.state.order_service
        )
        assert (
            app.state.checkout_service.cart_service is app.state.cart_service
        )
    assert client.is_closed
    dispose.assert_awaited_once()


def test_lifespan_fails_closed_without_keys(monkeypatch, tmp_path):
    monkeypatch.setattr(
        settings, "JWT_PRIVATE_KEY_PATH", str(tmp_path / "missing.pem")
    )
    with pytest.raises(JwtKeyConfigurationError):
        with TestClient(app):
            pass
