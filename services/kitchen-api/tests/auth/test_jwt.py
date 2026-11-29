import json
from datetime import datetime, timezone
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from app.modules.auth import jwt as jwt_module
from app.modules.auth.errors import (
    InvalidAccessTokenError,
    JwtKeyConfigurationError,
)
from app.modules.auth.tokens.jwt import JwtTokenService
from app.modules.users.models.user import UserRole

pytestmark = pytest.mark.unit


@pytest.fixture
def service(jwt_key_files):
    return JwtTokenService.from_pem_files(
        *jwt_key_files, issuer="avito-kitchen", key_id="kitchen-key-1"
    )


def signed_token(service, changes=None, headers=None, key=None):
    token = service.create_access_token(uuid4(), uuid4(), UserRole.CUSTOMER)
    payload = jwt.decode(token, options={"verify_signature": False})
    payload.update(changes or {})
    return jwt.encode(
        payload,
        key or service._private_key,
        algorithm="RS256",
        headers={"typ": "at+jwt", "kid": "kitchen-key-1"} | (headers or {}),
    )


def test_issued_token_has_expected_contract_and_unique_id(service):
    user_id, session_id = uuid4(), uuid4()
    first = service.create_access_token(user_id, session_id, UserRole.ADMIN)
    second = service.create_access_token(user_id, session_id, UserRole.ADMIN)
    header = jwt.get_unverified_header(first)
    payload = jwt.decode(
        first,
        service._public_key,
        algorithms=["RS256"],
        audience="kitchen-api",
        issuer="avito-kitchen",
    )
    assert header == {"alg": "RS256", "typ": "at+jwt", "kid": "kitchen-key-1"}
    assert set(payload) == {
        "iss",
        "aud",
        "sub",
        "sid",
        "jti",
        "role",
        "iat",
        "exp",
    }
    assert payload["exp"] - payload["iat"] == 900
    claims = service.verify_access_token(first)
    assert claims.user_id == user_id
    assert claims.session_id == session_id
    assert claims.role is UserRole.ADMIN
    assert claims.token_id != service.verify_access_token(second).token_id


@pytest.mark.parametrize(
    "changes",
    [
        {"iss": "other"},
        {"aud": "restaurant-admin"},
        {"aud": ["kitchen-api"]},
        {"sub": "wrong"},
        {"sid": "wrong"},
        {"jti": "wrong"},
        {"role": "owner"},
        {"role": 1},
        {"iat": "123"},
        {"iat": True},
        {"iat": 1.5},
        {"exp": "123"},
        {"exp": True},
        {"exp": 1.5},
    ],
)
def test_rejects_invalid_claims(service, changes):
    if "iat" in changes and type(changes["iat"]) in (str, float):
        valid_iat = int(datetime.now(timezone.utc).timestamp())
        changes = {
            "iat": str(valid_iat)
            if type(changes["iat"]) is str
            else float(valid_iat)
        }
    if "exp" in changes and type(changes["exp"]) in (str, float):
        valid_exp = int(datetime.now(timezone.utc).timestamp()) + 900
        changes = {
            "exp": str(valid_exp)
            if type(changes["exp"]) is str
            else float(valid_exp)
        }
    with pytest.raises(InvalidAccessTokenError):
        service.verify_access_token(signed_token(service, changes))


@pytest.mark.parametrize(
    "claim", ["iss", "aud", "sub", "sid", "jti", "role", "iat", "exp"]
)
def test_rejects_missing_claim(service, claim):
    token = service.create_access_token(uuid4(), uuid4(), UserRole.CUSTOMER)
    payload = jwt.decode(token, options={"verify_signature": False})
    payload.pop(claim)
    bad = jwt.encode(
        payload,
        service._private_key,
        algorithm="RS256",
        headers={"typ": "at+jwt", "kid": "kitchen-key-1"},
    )
    with pytest.raises(InvalidAccessTokenError):
        service.verify_access_token(bad)


def test_rejects_invalid_time_windows(service, monkeypatch):
    fixed_time = datetime(2030, 1, 1, tzinfo=timezone.utc)

    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed_time

    monkeypatch.setattr(jwt_module, "datetime", FixedDateTime)
    monkeypatch.setattr(jwt.api_jwt, "datetime", FixedDateTime)
    now = int(fixed_time.timestamp())
    for issued_at, expires_at in [
        (now - 901, now - 1),
        (now + 10, now + 100),
        (now - 10, now - 10),
        (now, now - 1),
        (now - 1, now + 901),
    ]:
        with pytest.raises(InvalidAccessTokenError):
            service.verify_access_token(
                signed_token(service, {"iat": issued_at, "exp": expires_at})
            )


@pytest.mark.parametrize("headers", [{"typ": "JWT"}, {"kid": "other"}])
def test_rejects_invalid_header(service, headers):
    with pytest.raises(InvalidAccessTokenError):
        service.verify_access_token(signed_token(service, headers=headers))


@pytest.mark.parametrize(
    ("missing", "headers"),
    [
        ("typ", {"typ": None, "kid": "kitchen-key-1"}),
        ("kid", {"typ": "at+jwt"}),
    ],
)
def test_rejects_missing_header_with_valid_signature(
    service, missing, headers
):
    token = service.create_access_token(uuid4(), uuid4(), UserRole.CUSTOMER)
    payload = jwt.decode(token, options={"verify_signature": False})
    bad = jwt.encode(
        payload, service._private_key, algorithm="RS256", headers=headers
    )
    assert missing not in jwt.get_unverified_header(bad)
    with pytest.raises(InvalidAccessTokenError):
        service.verify_access_token(bad)


def test_rejects_payload_changed_without_resigning(service):
    token = service.create_access_token(uuid4(), uuid4(), UserRole.CUSTOMER)
    header, payload, signature = token.split(".")
    changed_payload = json.loads(jwt.utils.base64url_decode(payload))
    changed_payload["role"] = "admin"
    changed = jwt.utils.base64url_encode(
        json.dumps(changed_payload, separators=(",", ":")).encode()
    ).decode()
    with pytest.raises(InvalidAccessTokenError):
        service.verify_access_token(f"{header}.{changed}.{signature}")


def test_rejects_changed_signature(service):
    token = service.create_access_token(uuid4(), uuid4(), UserRole.CUSTOMER)
    header, payload, signature = token.split(".")
    changed_signature = ("A" if signature[0] != "A" else "B") + signature[1:]
    with pytest.raises(InvalidAccessTokenError):
        service.verify_access_token(f"{header}.{payload}.{changed_signature}")


def test_rejects_invalid_signature_and_structure(service):
    token = service.create_access_token(uuid4(), uuid4(), UserRole.CUSTOMER)
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    for bad in ["bad", token + "x", signed_token(service, key=other_key)]:
        with pytest.raises(InvalidAccessTokenError):
            service.verify_access_token(bad)


def test_rejects_wrong_algorithms(service):
    payload = jwt.decode(
        service.create_access_token(uuid4(), uuid4(), UserRole.CUSTOMER),
        options={"verify_signature": False},
    )
    for algorithm, key in [("none", None), ("HS256", "x" * 32)]:
        bad = jwt.encode(
            payload,
            key,
            algorithm=algorithm,
            headers={"typ": "at+jwt", "kid": "kitchen-key-1"},
        )
        with pytest.raises(InvalidAccessTokenError):
            service.verify_access_token(bad)


def test_rejects_missing_corrupt_and_mismatched_keys(
    service, jwt_key_files, tmp_path
):
    private_path, public_path = jwt_key_files
    bad_path = tmp_path / "bad.pem"
    bad_path.write_text("bad")
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    for paths in [
        (tmp_path / "missing.pem", public_path),
        (bad_path, public_path),
        (private_path, bad_path),
    ]:
        with pytest.raises(JwtKeyConfigurationError):
            JwtTokenService.from_pem_files(
                *paths, issuer="avito-kitchen", key_id="kitchen-key-1"
            )
    with pytest.raises(JwtKeyConfigurationError):
        JwtTokenService(
            other_key,
            service._public_key,
            issuer="avito-kitchen",
            key_id="kitchen-key-1",
        )
    with pytest.raises(JwtKeyConfigurationError):
        JwtTokenService(
            rsa.generate_private_key(public_exponent=65537, key_size=1024),
            service._public_key,
            issuer="avito-kitchen",
            key_id="kitchen-key-1",
        )
    ec_key = ec.generate_private_key(ec.SECP256R1())
    with pytest.raises(JwtKeyConfigurationError):
        JwtTokenService(
            ec_key,
            service._public_key,
            issuer="avito-kitchen",
            key_id="kitchen-key-1",
        )


def test_missing_key_files_are_not_generated(tmp_path):
    private_path = tmp_path / "private.pem"
    public_path = tmp_path / "public.pem"
    with pytest.raises(JwtKeyConfigurationError):
        JwtTokenService.from_pem_files(
            private_path,
            public_path,
            issuer="avito-kitchen",
            key_id="kitchen-key-1",
        )
    assert not private_path.exists()
    assert not public_path.exists()
