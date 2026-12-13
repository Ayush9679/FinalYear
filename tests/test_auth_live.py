import asyncio
import os
import socket
import subprocess
import sys
from datetime import timedelta
from secrets import token_urlsafe
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import get_settings
from app.core.database import make_engine
from app.core.security import hasher, refresh_digest
from app.main import create_app
from app.models.auth import AuthSession, RefreshToken, User, UserPreferences
from app.services import auth

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.getenv("ECONAV_LIVE_DB_TESTS") != "1", reason="Opt-in isolated database"),
]
AUTH = "/api/v1/auth"
ME = "/api/v1/users/me"


@pytest.fixture
async def isolated():
    settings = get_settings().model_copy(update={"ENVIRONMENT": "testing"})
    engine = make_engine(settings, settings.migration_database_url())
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    emails: list[str] = []

    def identity():
        email = f"econav-test-{uuid4().hex}@example.com"
        emails.append(email)
        return {"email": email, "full_name": "Temporary Test User", "password": token_urlsafe(24)}

    try:
        yield settings, sessions, identity
    finally:
        try:
            if emails:
                async with sessions.begin() as db:
                    await db.execute(delete(User).where(User.email.in_(emails)))
        finally:
            await engine.dispose()


def headers(pair):
    return {"Authorization": "Bearer " + pair["access_token"]}


async def register(client, account, **extra):
    response = await client.post(AUTH + "/register", json=account | extra)
    assert response.status_code == 201
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()


async def login(client, account, **extra):
    return await client.post(
        AUTH + "/login",
        json={"email": account["email"], "password": account["password"]} | extra,
    )


async def call_refresh(client, pair):
    return await client.post(AUTH + "/refresh", json={"refresh_token": pair["refresh_token"]})


@pytest.fixture
async def local_server(isolated):
    settings, _, _ = isolated
    assert settings.runtime_database_url() == get_settings().isolated_database_url()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "uvicorn",
        "app.main:create_app",
        "--factory",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--no-access-log",
        "--no-proxy-headers",
        env=os.environ | {"ENVIRONMENT": "testing"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{port}",
            timeout=20,
            trust_env=False,
        ) as client:
            for _ in range(80):
                if process.returncode is not None:
                    pytest.fail("Local Uvicorn failed to start.")
                try:
                    status = (await client.get("/health")).status_code
                except httpx.ConnectError:
                    await asyncio.sleep(0.1)
                else:
                    assert status == 200
                    break
            else:
                pytest.fail("Timed out waiting for local Uvicorn.")
            yield client
    finally:
        if process.returncode is None:
            process.terminate()
        await asyncio.wait_for(process.wait(), timeout=10)


async def test_running_api_lifecycle(isolated, local_server):
    _, sessions, identity = isolated
    client = local_server
    for path in ("/", "/health", "/ready", "/api/v1/health", "/docs", "/openapi.json"):
        assert (await client.get(path)).status_code == 200
    account = identity()
    first = await register(client, account, device_name="First device")
    user_id = UUID(first["user"]["id"])
    assert (await client.get(ME, headers=headers(first))).json() == first["user"]
    path = ME + "/preferences"
    defaults = (await client.get(path, headers=headers(first))).json()
    assert defaults == {
        "heat_priority": 50,
        "pollution_priority": 50,
        "time_priority": 50,
        "uncertainty_priority": 50,
        "walking_speed_kmh": 4.0,
        "max_detour_percent": 25,
        "prefer_shaded_paths": True,
    }
    update_result = await client.patch(path, headers=headers(first), json={"heat_priority": 80})
    assert update_result.status_code == 200 and update_result.json()["heat_priority"] == 80
    second_login = await login(client, account, device_name="Second device")
    assert second_login.status_code == 200
    second = second_login.json()
    listing = (await client.get(AUTH + "/sessions", headers=headers(first))).json()
    assert {row["device_name"]: row["current"] for row in listing} == {
        "First device": True,
        "Second device": False,
    }
    assert (await client.get(path, headers=headers(second))).json()["heat_priority"] == 80

    rotated = await call_refresh(client, first)
    assert rotated.status_code == 200
    successor = rotated.json()
    assert (await call_refresh(client, first)).status_code == 401
    assert (await call_refresh(client, successor)).status_code == 401
    assert (await client.get(ME, headers=headers(successor))).status_code == 401
    assert (await client.get(ME, headers=headers(second))).status_code == 200

    old_session_ids = [UUID(row["id"]) for row in listing]
    async with sessions() as db:
        stored = await db.get(User, user_id)
        assert hasher.verify(stored.password_hash, account["password"])
        tokens = (
            await db.scalars(
                select(RefreshToken).where(RefreshToken.session_id.in_(old_session_ids))
            )
        ).all()
        digests = {refresh_digest(pair["refresh_token"]) for pair in (first, successor, second)}
        assert {row.token_hash for row in tokens} == digests
        first_id = next(UUID(row["id"]) for row in listing if row["current"])
        revoked = await db.get(AuthSession, first_id)
        assert revoked.revocation_reason == "refresh_reuse"
        assert all(row.revoked_at for row in tokens if row.session_id == first_id)

    password = token_urlsafe(24)
    bad_change = await client.post(
        AUTH + "/change-password",
        headers=headers(second),
        json={"current_password": "incorrect", "new_password": password},
    )
    assert bad_change.status_code == 401
    result = await client.post(
        AUTH + "/change-password",
        headers=headers(second),
        json={"current_password": account["password"], "new_password": password},
    )
    assert result.status_code == 204
    assert (await client.get(ME, headers=headers(second))).status_code == 401
    assert (await call_refresh(client, second)).status_code == 401
    assert (await login(client, account)).status_code == 401
    new_login = await login(client, account | {"password": password})
    assert new_login.status_code == 200
    final = new_login.json()
    remaining = (await client.get(AUTH + "/sessions", headers=headers(final))).json()
    old_session_ids.extend(UUID(row["id"]) for row in remaining)
    wrong_delete = await client.request(
        "DELETE",
        ME,
        headers=headers(final),
        json={"current_password": "incorrect"},
    )
    assert wrong_delete.status_code == 401
    result = await client.request(
        "DELETE",
        ME,
        headers=headers(final),
        json={"current_password": password},
    )
    assert result.status_code == 204
    assert (await client.get(ME, headers=headers(final))).status_code == 401
    assert (await call_refresh(client, final)).status_code == 401
    async with sessions() as db:
        assert await db.get(User, user_id) is None
        assert await db.get(UserPreferences, user_id) is None
        assert await db.scalar(select(AuthSession.id).where(AuthSession.user_id == user_id)) is None
        assert (
            await db.scalar(
                select(RefreshToken.id).where(RefreshToken.session_id.in_(old_session_ids))
            )
            is None
        )


async def test_concurrent_registration_and_rotation(isolated, client_for):
    settings, sessions, identity = isolated
    async with client_for(create_app(settings)) as client:
        account = identity()
        results = await asyncio.gather(
            *(
                client.post(AUTH + "/register", json=account | {"email": email})
                for email in (account["email"], account["email"].upper())
            )
        )
        assert sorted(result.status_code for result in results) == [201, 409]
        pair = next(result.json() for result in results if result.status_code == 201)
        user_id = UUID(pair["user"]["id"])
        assert (await client.post(AUTH + "/register", json=account)).status_code == 409
        async with sessions() as db:
            assert await db.get(UserPreferences, user_id) is not None
        results = await asyncio.gather(call_refresh(client, pair), call_refresh(client, pair))
        assert sorted(result.status_code for result in results) == [200, 401]
        successor = next(result.json() for result in results if result.status_code == 200)
        assert (await client.get(ME, headers=headers(successor))).status_code == 401
        async with sessions() as db:
            tokens = (
                await db.scalars(
                    select(RefreshToken).join(AuthSession).where(AuthSession.user_id == user_id)
                )
            ).all()
            assert len(tokens) == 2
            assert all(row.revoked_at for row in tokens)


async def test_expired_inactive_and_registration_rollback(isolated, client_for, monkeypatch):
    settings, sessions, identity = isolated
    async with client_for(create_app(settings)) as client:
        failed = identity()

        def fail_issuance(*args):
            raise RuntimeError("controlled issuance failure")

        with monkeypatch.context() as patch:
            patch.setattr(auth, "issue_pair", fail_issuance)
            result = await client.post(AUTH + "/register", json=failed)
            assert result.status_code == 500 and "issuance" not in result.text
        async with sessions() as db:
            assert await db.scalar(select(User.id).where(User.email == failed["email"])) is None

        account = identity()
        first = await register(client, account)
        unknown = await login(client, identity())
        wrong = await login(client, account, password="incorrect")
        assert unknown.status_code == wrong.status_code == 401
        assert unknown.json()["error"]["code"] == wrong.json()["error"]["code"]
        user_id = UUID(first["user"]["id"])
        async with sessions.begin() as db:
            await db.execute(
                update(RefreshToken)
                .where(RefreshToken.token_hash == refresh_digest(first["refresh_token"]))
                .values(expires_at=auth.utcnow() - timedelta(seconds=1))
            )
        assert (await call_refresh(client, first)).status_code == 401
        fresh = (await login(client, account)).json()
        async with sessions.begin() as db:
            await db.execute(
                update(AuthSession)
                .where(AuthSession.user_id == user_id)
                .values(expires_at=auth.utcnow() - timedelta(seconds=1))
            )
        assert (await call_refresh(client, fresh)).status_code == 401
        assert (await client.get(ME, headers=headers(fresh))).status_code == 401
        async with sessions.begin() as db:
            await db.execute(update(User).where(User.id == user_id).values(is_active=False))
        assert (await login(client, account)).status_code == 401


async def test_ownership_preferences_and_logout(isolated, client_for):
    settings, sessions, identity = isolated
    async with client_for(create_app(settings)) as client:
        a_account = identity()
        a = await register(client, a_account)
        b = await register(client, identity())
        b_session = (await client.get(AUTH + "/sessions", headers=headers(b))).json()[0]["id"]
        assert (
            await client.delete(AUTH + "/sessions/" + b_session, headers=headers(a))
        ).status_code == 404
        assert (await client.get(ME, headers=headers(b))).status_code == 200
        response = await client.patch(ME, headers=headers(a), json={"full_name": "Updated"})
        assert response.status_code == 200 and response.json()["full_name"] == "Updated"
        assert (
            await client.patch(ME, headers=headers(a), json={"email": "other@example.com"})
        ).status_code == 422
        path = ME + "/preferences"
        assert (
            await client.patch(path, headers=headers(a), json={"heat_priority": 101})
        ).status_code == 422
        all_zero = {
            f"{field}_priority": 0 for field in ("heat", "pollution", "time", "uncertainty")
        }
        assert (await client.patch(path, headers=headers(a), json=all_zero)).status_code == 422
        assert (
            await client.patch(path, headers=headers(a), json={"heat_priority": 2})
        ).status_code == 200
        assert (await client.get(path, headers=headers(b))).json()["heat_priority"] == 50
        with pytest.raises(IntegrityError):
            async with sessions.begin() as db:
                await db.execute(
                    update(UserPreferences)
                    .where(UserPreferences.user_id == UUID(a["user"]["id"]))
                    .values(**all_zero)
                )

        a2 = (await login(client, a_account)).json()
        devices = (await client.get(AUTH + "/sessions", headers=headers(a))).json()
        other = next(row["id"] for row in devices if not row["current"])
        assert (
            await client.delete(AUTH + "/sessions/" + other, headers=headers(a))
        ).status_code == 204
        assert (await call_refresh(client, a2)).status_code == 401
        a3 = (await login(client, a_account)).json()
        assert (await client.post(AUTH + "/logout", headers=headers(a))).status_code == 204
        assert (await client.get(ME, headers=headers(a))).status_code == 401
        assert (await client.get(ME, headers=headers(a3))).status_code == 200
        a4 = (await login(client, a_account)).json()
        assert (await client.post(AUTH + "/logout-all", headers=headers(a3))).status_code == 204
        for tokens in (a3, a4):
            assert (await client.get(ME, headers=headers(tokens))).status_code == 401
            assert (await call_refresh(client, tokens)).status_code == 401
