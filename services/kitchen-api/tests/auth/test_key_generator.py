import os
import stat
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from scripts.generate_jwt_keys import main

pytestmark = pytest.mark.unit


def test_generator_creates_valid_pair_in_temporary_directory(tmp_path, capsys):
    secrets_dir = tmp_path / "secrets"
    main(secrets_dir)
    private_path = secrets_dir / "jwt_private.pem"
    public_path = secrets_dir / "jwt_public.pem"
    private_key = serialization.load_pem_private_key(
        private_path.read_bytes(), password=None
    )
    public_key = serialization.load_pem_public_key(public_path.read_bytes())
    assert isinstance(private_key, rsa.RSAPrivateKey)
    assert private_key.key_size == 2048
    assert (
        private_key.public_key().public_numbers()
        == public_key.public_numbers()
    )
    assert "generated" in capsys.readouterr().out


@pytest.mark.parametrize(
    "existing_name", ["jwt_private.pem", "jwt_public.pem"]
)
def test_generator_preserves_existing_key_file(tmp_path, existing_name):
    secrets_dir = tmp_path / "secrets"
    secrets_dir.mkdir()
    existing_path = secrets_dir / existing_name
    existing_path.write_bytes(b"existing user key")
    with pytest.raises(SystemExit, match="already exists"):
        main(secrets_dir)
    assert existing_path.read_bytes() == b"existing user key"
    other_name = (
        "jwt_public.pem"
        if existing_name == "jwt_private.pem"
        else "jwt_private.pem"
    )
    assert not (secrets_dir / other_name).exists()


def test_generator_preserves_pair_on_second_run(tmp_path):
    secrets_dir = tmp_path / "secrets"
    main(secrets_dir)
    private_path = secrets_dir / "jwt_private.pem"
    public_path = secrets_dir / "jwt_public.pem"
    before = (private_path.read_bytes(), public_path.read_bytes())
    with pytest.raises(SystemExit, match="already exists"):
        main(secrets_dir)
    assert (private_path.read_bytes(), public_path.read_bytes()) == before


@pytest.mark.skipif(os.name != "posix", reason="POSIX file mode only")
def test_private_file_mode_is_no_wider_than_0600(tmp_path):
    private_path = tmp_path / "secrets" / "jwt_private.pem"
    main(private_path.parent)
    assert stat.S_IMODE(private_path.stat().st_mode) & ~0o600 == 0


def test_generator_reports_failure_and_removes_only_its_new_file(
    tmp_path, monkeypatch, capsys
):
    secrets_dir = tmp_path / "secrets"
    public_path = secrets_dir / "jwt_public.pem"
    original_open = Path.open

    def fail_public_write(path, *args, **kwargs):
        if path == public_path:
            raise OSError("simulated public key write failure")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_public_write)
    with pytest.raises(OSError, match="simulated"):
        main(secrets_dir)
    assert not (secrets_dir / "jwt_private.pem").exists()
    assert not public_path.exists()
    assert capsys.readouterr().out == ""
