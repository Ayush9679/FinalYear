# Health, logs, and monitoring

`/health` confirms the ASGI process is serving. `/ready` probes PostgreSQL/PostGIS
and configured Redis within a timeout. Redis is essential for production rate
limits; loss makes the app unready and guarded requests return 503.

The request logger emits a request ID, route template, method, status, and
duration. It avoids raw paths, query strings, body content, GPS coordinates,
tokens and exception messages. Unexpected errors report only an exception type.
`/metrics` exports process-local Prometheus counters and latency histograms by
method, route template and response status. It omits the metrics request itself
and uses no raw URL, query, session ID, coordinate, or body labels. Scrape every
worker or aggregate in the runtime. No trace exporter, alert rules, or retention
policy is configured; connect the metrics and structured logs to the runtime
and define alert/retention rules there.
