# Production readiness

Read [production operations](production_operations.md),
[security](security.md), [observability](observability.md),
[deployment](deployment.md), and [provider terms](provider_terms.md).

Production requires a managed TLS PostgreSQL service, a separate direct
migration endpoint, a TLS Redis endpoint, explicit trusted hosts/CORS, and
secret-manager supplied keys. Migrations are manual release jobs and never run
at API startup. Redis-backed navigation has been verified locally across two
workers. Provider and graph caches remain per-process. This is local production-
like verification, not a public deployment or end-to-end production claim.
