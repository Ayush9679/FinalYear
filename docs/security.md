# Security controls and limitations

- JWT keys must be fresh 32-byte hex secrets; production requires explicit
  trusted hosts, TLS PostgreSQL, and TLS Redis.
- CORS is an explicit origin allowlist. Forwarded client IP headers are not
  trusted; configure a reviewed proxy policy before using client IP based
  quotas behind a proxy.
- Shared Redis Lua counters enforce atomic fixed-window limits. If configured
  Redis fails, requests fail closed and readiness fails. Development without
  Redis uses bounded process-local counters only.
- Request logs use route templates and omit query strings, bodies and session
  identifiers. Generic errors hide exception details. Response headers set
  no-store, nosniff, frame denial, referrer policy and request IDs.
- Passwords use Argon2id and refresh tokens are hashed and rotated. Verification
  and recovery tokens use 32 random bytes, store only SHA-256 digests, expire,
  and are consumed atomically. Issuing a replacement invalidates earlier
  unconsumed tokens. Password reset revokes all active sessions and refresh
  tokens. Recovery requests return the same 202 response for known and unknown
  email addresses.
- Existing users migrate with `email_verified=false`; they can continue logging
  in and using guest navigation. No authenticated capability is currently
  restricted by this flag. New accounts remain unverified until the email token
  is consumed. The account API exposes the state in user responses.
- Local Compose uses Mailpit and binds its web interface only to loopback.
  Production rejects Mailpit and requires TLS SMTP plus an HTTPS account-link
  base. No external email provider is configured in this project.
- Guest navigation tokens are high-entropy bearer credentials; only their
  SHA-256 digests are stored in Redis. Send them only over TLS. Redis stores
  bounded current session state and matched-position context with an idle TTL
  and absolute maximum lifetime; it does not store observation histories.
- The Redis lease is renewed while one worker owns a session operation. Writes
  compare the lease token, so a worker that loses the lease cannot overwrite a
  newer record. The configured Compose Redis disables disk persistence. Do not
  enable Redis snapshots/backups for navigation data without an explicit
  retention/privacy decision.
