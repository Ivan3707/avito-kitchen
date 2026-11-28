import importlib.util
from pathlib import Path

import pytest

from app.core.config import Settings

pytestmark = pytest.mark.unit


def test_config_import_in_docker_layout_without_resolving_repo_path(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("JWT_PRIVATE_KEY_PATH", raising=False)
    monkeypatch.delenv("JWT_PUBLIC_KEY_PATH", raising=False)
    docker_config = tmp_path / "app" / "app" / "core" / "config.py"
    docker_config.parent.mkdir(parents=True)
    source = Path(__file__).resolve().parents[2] / "app/core/config.py"
    docker_config.write_bytes(source.read_bytes())
    spec = importlib.util.spec_from_file_location(
        "docker_config", docker_config
    )
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///unused")

    def unexpected_resolve(self, *args, **kwargs):
        raise AssertionError("Config must not resolve a repository path")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "resolve", unexpected_resolve)
        spec.loader.exec_module(module)
    assert module.settings.JWT_PRIVATE_KEY_PATH == "/run/secrets/jwt_private"
    assert module.settings.JWT_PUBLIC_KEY_PATH == "/run/secrets/jwt_public"


def test_key_paths_can_be_overridden_by_environment(monkeypatch, tmp_path):
    private_path = tmp_path / "private.pem"
    public_path = tmp_path / "public.pem"
    monkeypatch.setenv("JWT_PRIVATE_KEY_PATH", str(private_path))
    monkeypatch.setenv("JWT_PUBLIC_KEY_PATH", str(public_path))
    settings = Settings(
        database_url="sqlite+aiosqlite:///unused", _env_file=None
    )
    assert settings.JWT_PRIVATE_KEY_PATH == str(private_path)
    assert settings.JWT_PUBLIC_KEY_PATH == str(public_path)


def test_key_paths_can_be_overridden_by_dotenv(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("JWT_PRIVATE_KEY_PATH", raising=False)
    monkeypatch.delenv("JWT_PUBLIC_KEY_PATH", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "JWT_PRIVATE_KEY_PATH=local/private.pem\n"
        "JWT_PUBLIC_KEY_PATH=local/public.pem\n"
    )
    settings = Settings(
        database_url="sqlite+aiosqlite:///unused", _env_file=env_file
    )
    assert settings.JWT_PRIVATE_KEY_PATH == "local/private.pem"
    assert settings.JWT_PUBLIC_KEY_PATH == "local/public.pem"
