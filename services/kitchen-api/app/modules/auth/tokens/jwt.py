"""Issuance and verification of Kitchen user access tokens."""

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import jwt
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.modules.auth.errors import (
    InvalidAccessTokenError,
    JwtKeyConfigurationError,
    TokenIssuanceError,
)
from app.modules.users.models.user import UserRole

ALGORITHM = "RS256"
TOKEN_TYPE = "at+jwt"
AUDIENCE = "kitchen-api"
ACCESS_TOKEN_TTL_SECONDS = 900
REQUIRED_CLAIMS = ("iss", "aud", "sub", "sid", "jti", "role", "iat", "exp")


@dataclass(frozen=True)
class AccessTokenClaims:
    issuer: str
    audience: str
    user_id: UUID
    session_id: UUID
    token_id: UUID
    role: UserRole
    issued_at: int
    expires_at: int


class JwtTokenService:
    def __init__(
        self,
        private_key: rsa.RSAPrivateKey,
        public_key: rsa.RSAPublicKey,
        *,
        issuer: str,
        key_id: str,
    ) -> None:
        if not issuer or not key_id:
            raise JwtKeyConfigurationError(
                "JWT issuer and key ID are required"
            )
        if (
            not isinstance(private_key, rsa.RSAPrivateKey)
            or not isinstance(public_key, rsa.RSAPublicKey)
            or private_key.key_size < 2048
            or public_key.key_size < 2048
            or private_key.public_key().public_numbers()
            != public_key.public_numbers()
        ):
            raise JwtKeyConfigurationError("Invalid JWT RSA key pair")
        self._private_key = private_key
        self._public_key = public_key
        self._issuer = issuer
        self._key_id = key_id

    @classmethod
    def from_pem_files(
        cls,
        private_key_path: str | Path,
        public_key_path: str | Path,
        *,
        issuer: str,
        key_id: str,
    ) -> "JwtTokenService":
        try:
            private_data = Path(private_key_path).read_bytes()
            public_data = Path(public_key_path).read_bytes()
            if not private_data.startswith(b"-----BEGIN PRIVATE KEY-----"):
                raise ValueError("Private key must be unencrypted PKCS#8 PEM")
            if not public_data.startswith(b"-----BEGIN PUBLIC KEY-----"):
                raise ValueError("Public key must be SubjectPublicKeyInfo PEM")
            private_key = serialization.load_pem_private_key(
                private_data, password=None
            )
            public_key = serialization.load_pem_public_key(public_data)
        except (OSError, ValueError, TypeError, UnsupportedAlgorithm) as exc:
            raise JwtKeyConfigurationError("Cannot load JWT RSA keys") from exc
        return cls(private_key, public_key, issuer=issuer, key_id=key_id)

    def create_access_token(
        self, user_id: UUID, session_id: UUID, role: UserRole
    ) -> str:
        if (
            not isinstance(user_id, UUID)
            or not isinstance(session_id, UUID)
            or not isinstance(role, UserRole)
        ):
            raise TokenIssuanceError("Invalid access token input")
        issued_at = int(datetime.now(timezone.utc).timestamp())
        payload = {
            "iss": self._issuer,
            "aud": AUDIENCE,
            "sub": str(user_id),
            "sid": str(session_id),
            "jti": str(uuid4()),
            "role": role.value,
            "iat": issued_at,
            "exp": issued_at + ACCESS_TOKEN_TTL_SECONDS,
        }
        try:
            return jwt.encode(
                payload,
                self._private_key,
                algorithm=ALGORITHM,
                headers={"typ": TOKEN_TYPE, "kid": self._key_id},
            )
        except jwt.PyJWTError as exc:
            raise TokenIssuanceError("Cannot issue access token") from exc

    def verify_access_token(self, token: str) -> AccessTokenClaims:
        try:
            header = jwt.get_unverified_header(token)
            if (
                header.get("alg") != ALGORITHM
                or header.get("typ") != TOKEN_TYPE
                or header.get("kid") != self._key_id
            ):
                raise InvalidAccessTokenError("Invalid access token")
            payload = jwt.decode(
                token,
                self._public_key,
                algorithms=[ALGORITHM],
                issuer=self._issuer,
                audience=AUDIENCE,
                leeway=0,
                options={"require": list(REQUIRED_CLAIMS), "strict_aud": True},
            )
            if not all(name in payload for name in REQUIRED_CLAIMS):
                raise InvalidAccessTokenError("Invalid access token")
            if (
                type(payload["iss"]) is not str
                or payload["iss"] != self._issuer
            ):
                raise InvalidAccessTokenError("Invalid access token")
            if type(payload["aud"]) is not str or payload["aud"] != AUDIENCE:
                raise InvalidAccessTokenError("Invalid access token")
            if (
                type(payload["iat"]) is not int
                or type(payload["exp"]) is not int
            ):
                raise InvalidAccessTokenError("Invalid access token")
            issued_at, expires_at = payload["iat"], payload["exp"]
            now = datetime.now(timezone.utc).timestamp()
            if (
                issued_at > now
                or expires_at <= now
                or expires_at <= issued_at
                or expires_at - issued_at > ACCESS_TOKEN_TTL_SECONDS
            ):
                raise InvalidAccessTokenError("Invalid access token")
            if any(
                type(payload[name]) is not str
                for name in ("sub", "sid", "jti", "role")
            ):
                raise InvalidAccessTokenError("Invalid access token")
            return AccessTokenClaims(
                issuer=payload["iss"],
                audience=payload["aud"],
                user_id=UUID(payload["sub"]),
                session_id=UUID(payload["sid"]),
                token_id=UUID(payload["jti"]),
                role=UserRole(payload["role"]),
                issued_at=issued_at,
                expires_at=expires_at,
            )
        except (jwt.PyJWTError, ValueError, TypeError, KeyError) as exc:
            raise InvalidAccessTokenError("Invalid access token") from exc
