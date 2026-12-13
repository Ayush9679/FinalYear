# Authentication and user management

## Local setup

Phase 2 uses the direct Neon development URL already configured as `MIGRATION_DATABASE_URL`. Keep the production URLs in their existing variables. Online Alembic accepts only a guarded development or testing target.

The app validates the signing key before startup. For a new checkout, run this from the project root after configuring `.env`. It appends a generated key without printing it and leaves an existing key in place.

```powershell
@'
from pathlib import Path
from secrets import token_hex
from dotenv import dotenv_values

path = Path(".env")
if "JWT_SECRET_KEY" not in dotenv_values(path):
    with path.open("ab") as env:
        env.write(b"\nJWT_SECRET_KEY=" + token_hex(32).encode("ascii") + b"\n")
'@ | .\venv\Scripts\python.exe -
.\venv\Scripts\python.exe -m alembic upgrade head
```

On macOS or Linux, pass the same Python body via a heredoc to `./venv/bin/python -`. The key is 32 random bytes encoded as 64 hexadecimal characters. `JWT_ISSUER` defaults to `econav-api` and `JWT_AUDIENCE` to `econav-mobile`. `ACCESS_TOKEN_EXPIRE_MINUTES` defaults to 15 and `REFRESH_TOKEN_EXPIRE_DAYS` to 30. HS256 is fixed in code. Use distinct signing keys across environments.

## API

All paths below are relative to `/api/v1`. Protected operations require `Authorization: Bearer <access_token>`.

| Method and path | Authentication | Success |
| --- | --- | --- |
| POST `/auth/register` | Public | 201, user and token pair |
| POST `/auth/login` | Email and password | 200, user and token pair |
| POST `/auth/refresh` | Opaque refresh token in JSON | 200, replacement pair and user |
| POST `/auth/logout` | Bearer | 204, revoke this device |
| POST `/auth/logout-all` | Bearer | 204, revoke all devices |
| POST `/auth/change-password` | Bearer and current password | 204, change password and revoke all devices |
| POST `/auth/verify-email` | One-time token in JSON | 204, mark the address verified |
| POST `/auth/resend-verification` | Bearer | 202, queue a new verification message if needed |
| POST `/auth/forgot-password` | Email in JSON | 202, same response for known and unknown accounts |
| POST `/auth/reset-password` | One-time token and new password | 204, reset and revoke all sessions |
| GET `/auth/sessions` | Bearer | 200, list current active devices |
| DELETE `/auth/sessions/{session_id}` | Bearer | 204, revoke one owned session |
| GET `/users/me` | Bearer | 200, public profile |
| PATCH `/users/me` | Bearer | 200, updated full name |
| DELETE `/users/me` | Bearer and current password | 204, permanently delete the account |
| GET `/users/me/preferences` | Bearer | 200, navigation preferences |
| PATCH `/users/me/preferences` | Bearer | 200, update supplied preferences |

Example registration body:

```json
{
  "email": "walker@example.com",
  "full_name": "Example Walker",
  "password": "<your long passphrase>",
  "device_name": "My phone"
}
```

Example login body:

```json
{
  "email": "walker@example.com",
  "password": "<your long passphrase>",
  "device_name": "My second phone"
}
```

Registration, login, and refresh return `access_token`, `refresh_token`, `token_type` (always `bearer`), `expires_in` (whole seconds), and `user` with `id`, `email`, `full_name`, and `email_verified`. Email addresses are normalized and unique. New registrations are unverified until a valid email token is consumed. Existing accounts migrate as unverified and may continue using the API while they verify. Guest navigation remains available. No authenticated capability is currently gated by `email_verified`; the flag is available for future policy decisions. Profile updates accept only `full_name`. New passwords must contain 15–256 characters. Spaces and long passphrases are supported.

Verification and recovery request bodies:

```json
{"token":"<one-time token>"}
```

```json
{"email":"walker@example.com"}
```

```json
{"token":"<one-time token>","new_password":"<15 or more characters>"}
```

Email tokens are generated from 32 cryptographically random bytes. Only their
SHA-256 digests are stored. Verification expires after 24 hours; recovery
expires after one hour. Replacement requests consume earlier unconsumed tokens.
Invalid, expired, superseded, and reused tokens return 400. Verification,
resend, recovery, and reset are rate-limited at 10, 5, 5, and 5 requests per
minute per direct peer. Recovery returns 202 for unknown addresses and hides
local delivery failures behind the same response. Resend requires a bearer
session and returns 202 whether already verified or not.

Password reset atomically consumes the token, replaces the Argon2id hash, and
revokes all active sessions and their refresh-token families. Old access and
refresh tokens then fail. Weak passwords return 422 before token consumption.
Email ownership does not currently gate login or guest navigation; product
owners can add a verified-email requirement to selected authenticated features
before public account onboarding.

Authentication failures return 401 and `WWW-Authenticate: Bearer`. Session lookups return 404 for missing or unowned sessions. Duplicate registration returns 409. Validation failures return 422. Throttling returns 429 with `Retry-After`. JSON errors include a request ID and stable code. Future guest endpoints can use the optional authentication dependency, which accepts an absent header and rejects an invalid supplied credential.

## Mobile sessions

Store refresh tokens in platform-secure storage backed by Android Keystore or iOS Keychain. Keep tokens out of query parameters, analytics, and ordinary application storage. Token responses use `Cache-Control: no-store`.

Send `{"refresh_token":"<current token>"}` to `/auth/refresh`. Serialize refresh requests across calls from the same device and replace the stored token pair together. Reuse of a consumed token revokes its entire device session, including the successor and access tokens. A lost refresh response may require login again. The device session expires at its original deadline even after refresh. Session listings show the informational device name, timestamps including the last refresh, and whether the session is current.

To change a password, send `current_password` and `new_password` to `/auth/change-password`, then sign in again. Account deletion accepts `current_password` in the DELETE body and cascades to preferences, sessions, and refresh-token records. Future location history will need its own deletion integration.

## Preferences

The four priority scores use a 0?100 scale and each defaults to 50. At least one priority must be greater than zero. `walking_speed_kmh` accepts 0.5?10 and defaults to 4.0. `max_detour_percent` accepts 0?100 and defaults to 25. `prefer_shaded_paths` defaults to true. PATCH leaves absent fields unchanged. These values represent navigation preferences. They have no medical interpretation.

## Persistence and deployment limits

`users` owns one `user_preferences` row and any number of `auth_sessions`. Each session UUID identifies its refresh-token family in `refresh_tokens`. Database constraints enforce normalized unique addresses, valid preferences, and at most one unconsumed and unrevoked refresh token per session. A PostgreSQL user-row lock serializes account and session writes. Passwords use Argon2id with salted hashes and rehashing on login. Refresh tokens contain 32 random bytes and are stored only as SHA-256 digests. A consumed token remains available for reuse detection until account records are deleted. Retention and cleanup for expired sessions should be defined before operating at scale.

The per-peer limits per 60-second window are 10 registrations, 15 logins, 30 refreshes, 10 password changes, 10 deletions, 10 verification submissions, and five each for resend, recovery, and reset. With Redis configured, counters are atomic and shared. The supplied server commands disable proxy-header interpretation. For a deployment behind a reverse proxy, trust forwarded peer metadata only from explicitly configured proxies. Account registration establishes an EcoNav account with an unverified email until the owner consumes the message token.

### Local and production email

Compose sends messages only to Mailpit. Its UI is bound to
`http://127.0.0.1:8025`; the SMTP port is internal to the Compose network.
The local link base defaults to `http://localhost:3000/account`. Set
`EMAIL_BACKEND=mailpit`, `EMAIL_HOST=mailpit`, and `EMAIL_PORT=1025` for local
testing. Do not use Mailpit in production. Production startup requires
`EMAIL_BACKEND=smtp`, a configured host, TLS, and an HTTPS
`ACCOUNT_LINK_BASE_URL`. Supply SMTP credentials through the deployment secret
manager and set `EMAIL_FROM`; no external provider or real delivery has been
configured or tested. If email delivery is disabled in development, registration
can create the account but message delivery returns a generic 503; log in and
resend after configuring a local transport.

The [README](../README.md) includes the default and opt-in test commands, guarded migrations, and local startup.
