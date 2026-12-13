"""Opt-in end-to-end account flow over loopback HTTP and Mailpit."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
API_URL = os.getenv("PHASE11_ACCOUNT_API")
MAILPIT_URL = os.getenv("PHASE11_MAILPIT_URL", "http://127.0.0.1:8025")
pytestmark = [
    pytest.mark.account_live,
    pytest.mark.skipif(not API_URL, reason="Loopback account API is not configured"),
]


def test_account_lifecycle_local_http_and_mailpit(tmp_path):
    output = tmp_path / "account-check.json"
    process = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/phase11_account_lifecycle_check.py"),
            "--api",
            API_URL,
            "--mailpit",
            MAILPIT_URL,
            "--output",
            str(output),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=90,
    )
    assert process.returncode == 0, (
        f"Local account check failed: {process.stderr or process.stdout}"
    )
    assert "token=" not in process.stdout
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["verification"] == {
        "resend_http": 202,
        "superseded_token_http": 400,
        "valid_token_http": 204,
        "expired_token_http": 400,
        "concurrent_consume_statuses": [204, 400],
        "reuse_http": 400,
        "verified_in_user_response": True,
    }
    assert result["recovery"] == {
        "known_email_http": 202,
        "unknown_email_http": 202,
        "weak_password_http": 422,
        "reset_http": 204,
        "expired_token_http": 400,
        "concurrent_consume_statuses": [204, 400],
        "replay_http": 400,
        "old_access_http": 401,
        "old_refresh_http": 401,
        "old_password_http": 401,
        "new_password_http": 200,
    }
    assert result["temporary_account_deleted"]
    assert all(row["statuses"] == {"200": row["requests"]} for row in result["authentication_load"])
