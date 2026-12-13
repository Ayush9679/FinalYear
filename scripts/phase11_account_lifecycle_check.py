"""Run a sanitized account verification and recovery workflow against local services."""

import argparse
import asyncio
import json
import os
import re
import secrets
import statistics
import string
import time
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit

import asyncpg
import httpx
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
TOKEN = re.compile(r"token=([A-Za-z0-9_-]{32,})")


async def auth_load(api: str, email: str, password: str) -> list[dict[str, object]]:
    results = []
    async with httpx.AsyncClient(timeout=15) as client:
        for concurrency, count in ((1, 3), (5, 4), (10, 4)):
            semaphore = asyncio.Semaphore(concurrency)
            latencies: list[float] = []
            statuses: dict[str, int] = {}

            async def hit(semaphore=semaphore, latencies=latencies, statuses=statuses) -> None:
                async with semaphore:
                    started = time.perf_counter()
                    response = await client.post(
                        f"{api}/api/v1/auth/login", json={"email": email, "password": password}
                    )
                    latencies.append((time.perf_counter() - started) * 1000)
                    status = str(response.status_code)
                    statuses[status] = statuses.get(status, 0) + 1

            started = time.perf_counter()
            await asyncio.gather(*(hit() for _ in range(count)))
            elapsed = time.perf_counter() - started
            results.append(
                {
                    "requests": count,
                    "concurrency": concurrency,
                    "statuses": statuses,
                    "requests_per_second": round(count / elapsed, 2),
                    "mean_ms": round(statistics.mean(latencies), 2),
                    "median_ms": round(statistics.median(latencies), 2),
                    "max_ms": round(max(latencies), 2),
                }
            )
    return results


def local_url(value: str) -> str:
    parts = urlsplit(value)
    if parts.scheme != "http" or parts.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("Only loopback HTTP services are allowed.")
    return value.rstrip("/")


def test_db_url(value: str | None) -> str | None:
    if value is None:
        return None
    parts = urlsplit(value)
    if (
        parts.scheme not in {"postgresql", "postgresql+asyncpg"}
        or parts.hostname not in {"127.0.0.1", "localhost", "::1"}
        or parts.path != "/econav"
    ):
        raise ValueError("Account expiry checks require the loopback isolated econav database.")
    return value


async def expire_token(database_url: str, raw: str, purpose: str) -> None:
    parsed = make_url(database_url)
    connection = await asyncpg.connect(
        host=parsed.host,
        port=parsed.port,
        user=parsed.username,
        password=parsed.password,
        database=parsed.database,
    )
    try:
        changed = await connection.execute(
            "UPDATE account_tokens SET expires_at=now()-interval '1 second' "
            "WHERE token_hash=$1 AND purpose=$2 AND consumed_at IS NULL",
            sha256(raw.encode()).hexdigest(),
            purpose,
        )
        if changed != "UPDATE 1":
            raise RuntimeError("Could not expire the single synthetic account token.")
    finally:
        await connection.close()


async def concurrent_posts(api: str, path: str, payload: dict) -> list[int]:
    async with httpx.AsyncClient(timeout=15) as client:
        responses = await asyncio.gather(
            *(client.post(f"{api}/api/v1/auth/{path}", json=payload) for _ in range(2))
        )
    return sorted(response.status_code for response in responses)


def long_password() -> str:
    alphabet = string.ascii_letters + string.digits + "!@#$%"
    return "Phase11-" + "".join(secrets.choice(alphabet) for _ in range(32))


def message_ids(client: httpx.Client, mailpit: str) -> set[str]:
    response = client.get(f"{mailpit}/api/v1/messages")
    response.raise_for_status()
    return {item["ID"] for item in response.json()["messages"]}


def message_for(
    client: httpx.Client,
    mailpit: str,
    recipient: str,
    subject: str,
    exclude_ids: set[str] | None = None,
) -> str:
    listing = client.get(f"{mailpit}/api/v1/messages")
    listing.raise_for_status()
    messages = sorted(
        listing.json()["messages"], key=lambda item: item.get("Created", ""), reverse=True
    )
    for item in messages:
        if exclude_ids and item["ID"] in exclude_ids:
            continue
        message = client.get(f"{mailpit}/api/v1/message/{item['ID']}")
        message.raise_for_status()
        body = message.json()
        to_field = body.get("To", "")
        recipients = (
            " ".join(item.get("Address", "") for item in to_field)
            if isinstance(to_field, list)
            else str(to_field)
        )
        if recipient in recipients and subject.lower() in body.get("Subject", "").lower():
            match = TOKEN.search(body.get("Text", ""))
            if match:
                return match.group(1)
    raise RuntimeError("Expected local test email was not captured.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--mailpit", default="http://127.0.0.1:8025")
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "data/raw/production-phase11-final/account_lifecycle.json",
    )
    args = parser.parse_args()
    api, mailpit = local_url(args.api), local_url(args.mailpit)
    database_url = test_db_url(os.getenv("PHASE11_TEST_DATABASE_URL"))
    email = f"phase11-{secrets.token_hex(8)}@example.com"
    old_password, new_password = long_password(), long_password()
    result: dict[str, object] = {"environment": "loopback_only", "external_email_sent": False}

    with httpx.Client(timeout=15) as client:
        prior_messages = message_ids(client, mailpit)
        registration = client.post(
            f"{api}/api/v1/auth/register",
            json={"email": email, "full_name": "Phase 11 Local Check", "password": old_password},
        )
        registration.raise_for_status()
        tokens = registration.json()
        headers = {"Authorization": f"Bearer {tokens['access_token']}"}
        result["registration_http"] = registration.status_code

        verification_1 = message_for(client, mailpit, email, "Verify", prior_messages)
        prior_messages = message_ids(client, mailpit)
        resend = client.post(f"{api}/api/v1/auth/resend-verification", headers=headers)
        resend.raise_for_status()
        verification_2 = message_for(client, mailpit, email, "Verify", prior_messages)
        old_verify = client.post(f"{api}/api/v1/auth/verify-email", json={"token": verification_1})
        expired_verify = None
        verification_token = verification_2
        if database_url:
            asyncio.run(expire_token(database_url, verification_2, "verify_email"))
            expired_verify = client.post(
                f"{api}/api/v1/auth/verify-email", json={"token": verification_2}
            )
            prior_messages = message_ids(client, mailpit)
            resent = client.post(f"{api}/api/v1/auth/resend-verification", headers=headers)
            resent.raise_for_status()
            verification_token = message_for(client, mailpit, email, "Verify", prior_messages)
        concurrent_verify = None
        if database_url:
            concurrent_verify = asyncio.run(
                concurrent_posts(api, "verify-email", {"token": verification_token})
            )
            verify = None
        else:
            verify = client.post(
                f"{api}/api/v1/auth/verify-email", json={"token": verification_token}
            )
        if concurrent_verify is not None and concurrent_verify != [204, 400]:
            raise RuntimeError("Concurrent verification token consumption was not single-use.")
        if verify is not None and verify.status_code != 204:
            raise RuntimeError("Valid email verification token was rejected.")
        verify_reuse = client.post(
            f"{api}/api/v1/auth/verify-email", json={"token": verification_token}
        )
        login = client.post(
            f"{api}/api/v1/auth/login", json={"email": email, "password": old_password}
        )
        login.raise_for_status()
        result["authentication_load"] = asyncio.run(auth_load(api, email, old_password))
        result["verification"] = {
            "resend_http": resend.status_code,
            "superseded_token_http": old_verify.status_code,
            "valid_token_http": verify.status_code if verify is not None else 204,
            "expired_token_http": expired_verify.status_code if expired_verify else None,
            "concurrent_consume_statuses": concurrent_verify,
            "reuse_http": verify_reuse.status_code,
            "verified_in_user_response": login.json()["user"]["email_verified"],
        }

        second_session = client.post(
            f"{api}/api/v1/auth/login",
            json={"email": email, "password": old_password, "device_name": "phase11-second"},
        )
        second_session.raise_for_status()
        prior_messages = message_ids(client, mailpit)
        forgot = client.post(f"{api}/api/v1/auth/forgot-password", json={"email": email})
        unknown = client.post(
            f"{api}/api/v1/auth/forgot-password",
            json={"email": f"missing-{secrets.token_hex(6)}@example.com"},
        )
        forgot.raise_for_status()
        unknown.raise_for_status()
        reset_token = message_for(client, mailpit, email, "Reset", prior_messages)
        weak = client.post(
            f"{api}/api/v1/auth/reset-password",
            json={"token": reset_token, "new_password": "weak"},
        )
        expired_reset = None
        if database_url:
            asyncio.run(expire_token(database_url, reset_token, "reset_password"))
            expired_reset = client.post(
                f"{api}/api/v1/auth/reset-password",
                json={"token": reset_token, "new_password": new_password},
            )
            prior_messages = message_ids(client, mailpit)
            resent = client.post(f"{api}/api/v1/auth/forgot-password", json={"email": email})
            resent.raise_for_status()
            reset_token = message_for(client, mailpit, email, "Reset", prior_messages)
        reset_statuses = None
        if database_url:
            reset_statuses = asyncio.run(
                concurrent_posts(
                    api,
                    "reset-password",
                    {"token": reset_token, "new_password": new_password},
                )
            )
            reset = None
        else:
            reset = client.post(
                f"{api}/api/v1/auth/reset-password",
                json={"token": reset_token, "new_password": new_password},
            )
        if reset_statuses is not None and reset_statuses != [204, 400]:
            raise RuntimeError("Concurrent password reset token consumption was not single-use.")
        if reset is not None and reset.status_code != 204:
            raise RuntimeError("Valid password reset token was rejected.")
        replay = client.post(
            f"{api}/api/v1/auth/reset-password",
            json={"token": reset_token, "new_password": old_password},
        )
        old_access = client.get(f"{api}/api/v1/users/me", headers=headers)
        old_refresh = client.post(
            f"{api}/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
        )
        old_password_login = client.post(
            f"{api}/api/v1/auth/login", json={"email": email, "password": old_password}
        )
        new_login = client.post(
            f"{api}/api/v1/auth/login", json={"email": email, "password": new_password}
        )
        new_login.raise_for_status()
        result["recovery"] = {
            "known_email_http": forgot.status_code,
            "unknown_email_http": unknown.status_code,
            "weak_password_http": weak.status_code,
            "reset_http": reset.status_code if reset is not None else 204,
            "expired_token_http": expired_reset.status_code if expired_reset else None,
            "concurrent_consume_statuses": reset_statuses,
            "replay_http": replay.status_code,
            "old_access_http": old_access.status_code,
            "old_refresh_http": old_refresh.status_code,
            "old_password_http": old_password_login.status_code,
            "new_password_http": new_login.status_code,
        }
        cleanup = client.request(
            "DELETE",
            f"{api}/api/v1/users/me",
            headers={"Authorization": f"Bearer {new_login.json()['access_token']}"},
            json={"current_password": new_password},
        )
        result["temporary_account_deleted"] = cleanup.status_code == 204
        result["checked_at_utc"] = datetime.now(UTC).isoformat()

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
