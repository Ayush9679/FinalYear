from datetime import UTC, datetime, timedelta
from secrets import token_hex
from uuid import uuid4

import jwt
import pytest
from pydantic import SecretStr

from app.core.exceptions import AppError
from app.core.security import Passwords, issue_access, new_refresh, read_access, refresh_digest
from app.main import create_app


def test_signing_key_is_required(settings):
    for key in (None, SecretStr("0" * 64), SecretStr("placeholder")):
        production = settings.model_copy(
            update={"ENVIRONMENT": "production", "JWT_SECRET_KEY": key}
        )
        with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
            create_app(production)


def test_access_round_trip(settings):
    now = datetime.now(UTC)
    user, session = uuid4(), uuid4()
    token = issue_access(settings, user, session, now, now + timedelta(minutes=15))
    assert read_access(settings, token) == (user, session)


@pytest.mark.parametrize(
    "change",
    [
        "expired",
        "signature",
        "issuer",
        "audience",
        "type",
        "algorithm",
        "unsigned",
        "subject",
        "session",
        "missing",
    ],
)
def test_invalid_access_tokens(settings, change):
    now = int(datetime.now(UTC).timestamp())
    claims = {
        "iss": settings.JWT_ISSUER,
        "aud": settings.JWT_AUDIENCE,
        "iat": now - 10,
        "exp": now + 900,
        "sub": str(uuid4()),
        "sid": str(uuid4()),
        "jti": str(uuid4()),
        "token_type": "access",
    }
    key, alg = settings.jwt_key(), "HS256"
    match change:
        case "expired":
            claims["exp"] = now - 1
        case "signature":
            key = bytes.fromhex(token_hex(32))
        case "issuer":
            claims["iss"] = "other"
        case "audience":
            claims["aud"] = "other"
        case "type":
            claims["token_type"] = "refresh"
        case "algorithm":
            alg, key = "HS384", bytes.fromhex(token_hex(64))
        case "unsigned":
            alg, key = "none", None
        case "subject":
            claims["sub"] = "invalid"
        case "session":
            claims["sid"] = "invalid"
        case "missing":
            del claims["jti"]
    with pytest.raises(AppError) as err:
        read_access(settings, jwt.encode(claims, key, algorithm=alg))
    assert err.value.status == 401


async def test_password_hashing():
    passwords = Passwords()
    password = "  a synthetic long passphrase  "
    passwords.dummy_hash = await passwords.hash("synthetic dummy passphrase")
    stored = await passwords.hash(password)
    assert stored.startswith("$argon2id$")
    assert await passwords.verify(stored, password)
    assert not await passwords.verify(stored, password.strip())
    assert not await passwords.verify(None, password)


def test_opaque_tokens_use_only_digests():
    raw, digest = new_refresh()
    assert len(raw) == 43 and len(digest) == 64
    assert digest == refresh_digest(raw)
    assert new_refresh()[1] != digest


async def test_openapi_and_authentication_headers(app, client_for):
    async with client_for(app) as client:
        schema = (await client.get("/openapi.json")).json()
        assert schema["paths"]["/api/v1/users/me"]["get"]["security"] == [{"HTTPBearer": []}]
        assert "security" not in schema["paths"]["/api/v1/auth/login"]["post"]
        response = await client.get("/api/v1/users/me")
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"


async def test_rate_limit_and_validation_do_not_leak_secrets(app, client_for, capsys):
    secret_marker = "test-secret-input-marker"
    async with client_for(app) as client:
        for _ in range(10):
            response = await client.post(
                "/api/v1/auth/register",
                json={"email": "invalid", "password": secret_marker},
                headers={"X-Forwarded-For": "198.51.100.50"},
            )
            assert response.status_code == 422
            assert secret_marker not in response.text
        response = await client.post(
            "/api/v1/auth/register",
            json={},
            headers={"X-Forwarded-For": "198.51.100.51"},
        )
        assert response.status_code == 429
        assert int(response.headers["Retry-After"]) > 0
    assert secret_marker not in capsys.readouterr().err


@pytest.mark.parametrize("password", ["short", "x" * 257])
async def test_registration_password_length(app, client_for, password):
    async with client_for(app) as client:
        result = await client.post(
            "/api/v1/auth/register",
            json={"email": "validation@example.com", "full_name": "Example", "password": password},
        )
        assert result.status_code == 422
        assert password not in result.text
