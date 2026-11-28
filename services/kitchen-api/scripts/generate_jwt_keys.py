"""Generate a local RSA pair for Compose without overwriting existing keys."""

import os
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


def main(secrets_dir: Path | None = None) -> None:
    if secrets_dir is None:
        secrets_dir = Path(__file__).resolve().parents[3] / "secrets"
    private_path = secrets_dir / "jwt_private.pem"
    public_path = secrets_dir / "jwt_public.pem"
    if private_path.exists() or public_path.exists():
        raise SystemExit("JWT key file already exists; no files were changed")
    secrets_dir.mkdir(exist_ok=True)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_data = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public_data = key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    descriptor = os.open(
        private_path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
        0o600,
    )
    public_created = False
    try:
        with os.fdopen(descriptor, "wb") as private_file:
            private_file.write(private_data)
        with public_path.open("xb") as public_file:
            public_created = True
            public_file.write(public_data)
    except OSError:
        if public_created:
            public_path.unlink(missing_ok=True)
        private_path.unlink(missing_ok=True)
        raise
    print("Local JWT RSA key pair generated in secrets/")


if __name__ == "__main__":
    main()
