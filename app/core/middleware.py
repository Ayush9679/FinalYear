import logging
from collections import Counter
from time import perf_counter
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.exceptions import AppError, error_response

logger = logging.getLogger("econav.requests")


class RequestMetrics:
    """Prometheus metrics with route-template-only labels."""

    buckets = (10, 50, 100, 250, 500, 1000, 2500, 5000)

    def __init__(self):
        self.requests = Counter()
        self.latencies = Counter()
        self.latency_sum = Counter()

    def record(self, method: str, path: str, status: int, duration_ms: float):
        labels = method, path, str(status)
        self.requests[labels] += 1
        self.latency_sum[labels] += duration_ms / 1000
        for bucket in self.buckets:
            if duration_ms <= bucket:
                self.latencies[(*labels, str(bucket))] += 1
        self.latencies[(*labels, "+Inf")] += 1

    def render(self) -> str:
        lines = [
            "# HELP econav_http_requests_total Completed HTTP requests.",
            "# TYPE econav_http_requests_total counter",
        ]
        for (method, path, status), count in sorted(self.requests.items()):
            base = f'method="{method}",path="{path}",status="{status}"'
            lines.append(f"econav_http_requests_total{{{base}}} {count}")
        lines.extend(
            [
                "# HELP econav_http_request_duration_seconds HTTP request duration.",
                "# TYPE econav_http_request_duration_seconds histogram",
            ]
        )
        for labels, count in sorted(self.requests.items()):
            method, path, status = labels
            base = f'method="{method}",path="{path}",status="{status}"'
            for bucket in (*self.buckets, "+Inf"):
                value = self.latencies[(*labels, str(bucket))]
                lines.append(
                    f'econav_http_request_duration_seconds_bucket{{{base},le="{bucket}"}} {value}'
                )
            lines.append(
                f"econav_http_request_duration_seconds_sum{{{base}}} {self.latency_sum[labels]}"
            )
            lines.append(f"econav_http_request_duration_seconds_count{{{base}}} {count}")
        return "\n".join(lines) + "\n"


class RequestContext:
    def __init__(
        self, app: ASGIApp, public_paths: tuple[str, ...], metrics: RequestMetrics | None = None
    ) -> None:
        self.app = app
        self.public_paths = frozenset(public_paths)
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope)
        request_id = request.state.request_id = uuid4().hex
        started = perf_counter()
        status = None

        async def send_with_headers(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Cache-Control"] = "no-store"
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        finally:
            # Route templates omit identifiers and raw URLs from access logs.
            route = getattr(scope.get("route"), "path", None)
            if route is None and scope["path"] in self.public_paths:
                route = scope["path"]
            logger.info(
                "request_finished",
                extra={
                    "fields": {
                        "request_id": request_id,
                        "method": request.method,
                        "path": route or "<unmatched>",
                        "status": status,
                        "duration_ms": round((perf_counter() - started) * 1000, 2),
                    }
                },
            )
            if self.metrics is not None and scope["path"] != "/metrics":
                self.metrics.record(
                    request.method,
                    route or "<unmatched>",
                    status or 500,
                    (perf_counter() - started) * 1000,
                )


class _BodyTooLarge(Exception):
    pass


class MaxRequestBody:
    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > self.max_bytes:
                    await error_response(
                        request, AppError(413, "REQUEST_TOO_LARGE", "Request body is too large.")
                    )(scope, receive, send)
                    return
            except ValueError:
                await error_response(
                    request, AppError(400, "INVALID_CONTENT_LENGTH", "Invalid request length.")
                )(scope, receive, send)
                return
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise _BodyTooLarge
            return message

        try:
            await self.app(scope, limited_receive, send)
        except _BodyTooLarge:
            await error_response(
                request, AppError(413, "REQUEST_TOO_LARGE", "Request body is too large.")
            )(scope, receive, send)


def metrics_response(metrics: RequestMetrics) -> PlainTextResponse:
    return PlainTextResponse(metrics.render(), media_type="text/plain; version=0.0.4")


class UnexpectedErrors:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def track_start(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, track_start)
        except Exception as exc:
            request = Request(scope)
            logger.error(
                "unexpected_error",
                extra={
                    "fields": {
                        "request_id": request.state.request_id,
                        "exception_type": type(exc).__name__,
                    }
                },
            )
            if started:
                # Abort a partial response without forwarding the original exception.
                raise RuntimeError("Response interrupted.") from None
            response = error_response(
                request, AppError(500, "INTERNAL_ERROR", "An internal error occurred.")
            )
            await response(scope, receive, send)
