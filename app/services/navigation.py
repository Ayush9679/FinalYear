"""Bounded, ephemeral navigation sessions; raw GPS is never persisted."""

import asyncio
import hashlib
import json
import secrets
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from time import monotonic, time
from uuid import UUID, uuid4

from fastapi.encoders import jsonable_encoder
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from redis.exceptions import RedisError

from app.core.exceptions import AppError
from app.schemas.environment import Point
from app.schemas.navigation import Location, Start
from app.schemas.routing import PuraJourney
from app.services.risk.scoring import Weights
from app.services.routing.exposure import (
    Accounting,
    Match,
    estimate,
    interval_parts,
    remaining,
    route_match,
)
from app.services.routing.graph import WGS84, Traversal
from app.services.routing.pura import Timeline
from app.services.routing.route_position import project_route


class _NavigationRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    version: int = Field(ge=1, le=1)
    id: UUID
    token_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    owner: UUID | None
    request: Start
    route: dict
    created: AwareDatetime
    status: str = Field(pattern=r"^(ACTIVE|PAUSED|REROUTING|ARRIVED|CANCELLED|EXPIRED)$")
    revision: int = Field(ge=1)
    state_revision: int = Field(ge=1)
    last_sequence: int | None = Field(default=None, ge=0)
    last_observed: AwareDatetime | None = None
    progress: float = Field(ge=0, le=1)
    off_route_count: int = Field(ge=0)
    latest: dict | None = None
    reliable_match: dict | None = None
    reliable_observed: AwareDatetime | None = None
    reliable_progress: float | None = Field(default=None, ge=0, le=1)
    off_route_since: AwareDatetime | None = None
    last_reroute_age: float | None = Field(default=None, ge=0)
    operation_pending: bool
    reroute_status: str | None = None
    last_forecast_age: float = Field(ge=0)
    forecast_status: str
    forecast_fingerprint: str | None = None
    exposure: dict
    timeline: dict | None
    exposure_pause_at: AwareDatetime | None = None


@dataclass
class Session:
    id: UUID
    token: str
    owner: UUID | None
    request: Start
    route: dict
    created: datetime
    status: str = "ACTIVE"
    revision: int = 1
    state_revision: int = 1
    last_sequence: int | None = None
    last_observed: datetime | None = None
    progress: float = 0.0
    off_route_count: int = 0
    latest: dict | None = None
    reliable_match: dict | None = None
    reliable_observed: datetime | None = None
    reliable_progress: float | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    off_route_since: datetime | None = None
    last_reroute_attempt: float = -float("inf")
    operation: object | None = None
    reroute_status: str | None = None
    last_forecast_check: float = field(default_factory=monotonic)
    forecast_status: str = "not_checked"
    forecast_fingerprint: str | None = None
    exposure: Accounting = field(default_factory=Accounting)
    exposure_graph: object | None = None
    exposure_timeline: object | None = None
    exposure_pause_at: datetime | None = None


class Navigation:
    """Ephemeral navigation state with versioned Redis transactions when configured."""

    def __init__(self, routing, settings, redis=None):
        self.routing, self.settings = routing, settings
        self.redis = redis
        self.redis_prefix = getattr(settings, "NAVIGATION_REDIS_PREFIX", "econav:navigation")
        self.sessions: dict[UUID, Session] = {}

    async def close(self):
        self.sessions.clear()

    def _session_key(self, ident):
        return f"{self.redis_prefix}:session:{ident}"

    def _lock_key(self, ident):
        return f"{self.redis_prefix}:lock:{ident}"

    def _active_key(self):
        return f"{self.redis_prefix}:active"

    def _idle_ttl(self):
        return getattr(self.settings, "NAVIGATION_SESSION_IDLE_SECONDS", 1800)

    def _max_lifetime(self):
        return getattr(self.settings, "NAVIGATION_SESSION_MAX_LIFETIME_SECONDS", 14400)

    def _snapshot(self, session):
        exposure = session.exposure
        previous = exposure.previous
        timeline = session.exposure_timeline
        payload = {
            "version": 1,
            "id": str(session.id),
            "token_hash": session.token,
            "owner": str(session.owner) if session.owner else None,
            "request": session.request.model_dump(mode="json"),
            "route": jsonable_encoder(session.route),
            "created": session.created.isoformat(),
            "status": session.status,
            "revision": session.revision,
            "state_revision": session.state_revision,
            "last_sequence": session.last_sequence,
            "last_observed": session.last_observed.isoformat() if session.last_observed else None,
            "progress": session.progress,
            "off_route_count": session.off_route_count,
            "latest": jsonable_encoder(session.latest),
            "reliable_match": jsonable_encoder(session.reliable_match),
            "reliable_observed": session.reliable_observed.isoformat()
            if session.reliable_observed
            else None,
            "reliable_progress": session.reliable_progress,
            "off_route_since": session.off_route_since.isoformat()
            if session.off_route_since
            else None,
            "last_reroute_age": max(0.0, monotonic() - session.last_reroute_attempt)
            if session.last_reroute_attempt != -float("inf")
            else None,
            "operation_pending": session.operation is not None,
            "reroute_status": session.reroute_status,
            "last_forecast_age": max(0.0, monotonic() - session.last_forecast_check),
            "forecast_status": session.forecast_status,
            "forecast_fingerprint": session.forecast_fingerprint,
            "exposure": {
                "cursor": exposure.cursor.isoformat() if exposure.cursor else None,
                "previous": vars(previous) if previous else None,
                "elapsed_seconds": exposure.elapsed_seconds,
                "known_seconds": exposure.known_seconds,
                "totals": exposure.totals,
                "unknown_reasons": exposure.unknown_reasons,
                "provenance": exposure.provenance,
                "last_interval": jsonable_encoder(exposure.last_interval),
            },
            "timeline": {
                "times": [stamp.isoformat() for stamp in timeline.times],
                "weather": timeline.weather,
                "pollution": timeline.pollution,
                "fingerprint": timeline.fingerprint,
            }
            if timeline is not None
            else None,
            "exposure_pause_at": session.exposure_pause_at.isoformat()
            if session.exposure_pause_at
            else None,
        }
        return json.dumps(payload, separators=(",", ":"), allow_nan=False)

    def _restore(self, raw):
        try:
            data = _NavigationRecord.model_validate_json(raw).model_dump(mode="json")
            exposure_data = data["exposure"]
            previous = exposure_data["previous"]
            exposure = Accounting(
                cursor=datetime.fromisoformat(exposure_data["cursor"])
                if exposure_data["cursor"]
                else None,
                previous=Match(**previous) if previous else None,
                elapsed_seconds=exposure_data["elapsed_seconds"],
                known_seconds=exposure_data["known_seconds"],
                totals=exposure_data["totals"],
                unknown_reasons=exposure_data["unknown_reasons"],
                provenance=exposure_data["provenance"],
                last_interval=exposure_data["last_interval"],
            )
            timeline_data = data["timeline"]
            timeline = (
                Timeline(
                    tuple(datetime.fromisoformat(stamp) for stamp in timeline_data["times"]),
                    tuple(timeline_data["weather"]),
                    tuple(timeline_data["pollution"]),
                    timeline_data["fingerprint"],
                )
                if timeline_data
                else None
            )
            session = Session(
                id=UUID(data["id"]),
                token=data["token_hash"],
                owner=UUID(data["owner"]) if data["owner"] else None,
                request=Start.model_validate(data["request"]),
                route=data["route"],
                created=datetime.fromisoformat(data["created"]),
                status=data["status"],
                revision=data["revision"],
                state_revision=data["state_revision"],
                last_sequence=data["last_sequence"],
                last_observed=datetime.fromisoformat(data["last_observed"])
                if data["last_observed"]
                else None,
                progress=data["progress"],
                off_route_count=data["off_route_count"],
                latest=data["latest"],
                reliable_match=data["reliable_match"],
                reliable_observed=datetime.fromisoformat(data["reliable_observed"])
                if data["reliable_observed"]
                else None,
                reliable_progress=data["reliable_progress"],
                off_route_since=datetime.fromisoformat(data["off_route_since"])
                if data["off_route_since"]
                else None,
                last_reroute_attempt=monotonic() - data["last_reroute_age"]
                if data["last_reroute_age"] is not None
                else -float("inf"),
                operation=None,
                reroute_status=data["reroute_status"],
                last_forecast_check=monotonic() - data["last_forecast_age"],
                forecast_status=data["forecast_status"],
                forecast_fingerprint=data["forecast_fingerprint"],
                exposure=exposure,
                exposure_timeline=timeline,
                exposure_pause_at=datetime.fromisoformat(data["exposure_pause_at"])
                if data["exposure_pause_at"]
                else None,
            )
            if data["operation_pending"] or session.status == "REROUTING":
                session.operation = None
                session.status = "ACTIVE"
                session.state_revision += 1
                session.reroute_status = "recovered_after_worker_restart"
            return session
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            raise AppError(
                503, "NAVIGATION_STATE_UNAVAILABLE", "Navigation state is unavailable."
            ) from None

    async def _persist_new(self, session):
        now = time()
        remaining = max(1, int(session.created.timestamp() + self._max_lifetime() - now))
        ttl = min(self._idle_ttl(), remaining)
        script = """
if redis.call('EXISTS', KEYS[1]) == 1 then return 0 end
redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[2])
redis.call('ZADD', KEYS[2], ARGV[3], ARGV[4])
return 1
"""
        try:
            saved = await self.redis.eval(
                script,
                2,
                self._session_key(session.id),
                self._active_key(),
                self._snapshot(session),
                ttl,
                now + ttl,
                str(session.id),
            )
            if not saved:
                raise AppError(503, "NAVIGATION_BUSY", "Navigation session capacity is reached.")
        except RedisError:
            raise AppError(
                503, "NAVIGATION_STORE_UNAVAILABLE", "Navigation is temporarily unavailable."
            ) from None

    async def _reserve_capacity(self, ident):
        script = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', ARGV[1])
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[3]) then return 0 end
redis.call('ZADD', KEYS[1], ARGV[2], ARGV[4])
return 1
"""
        now = time()
        try:
            reserved = await self.redis.eval(
                script,
                1,
                self._active_key(),
                now,
                now + self._idle_ttl(),
                getattr(self.settings, "NAVIGATION_SESSION_CAPACITY", 256),
                str(ident),
            )
        except RedisError:
            raise AppError(
                503, "NAVIGATION_STORE_UNAVAILABLE", "Navigation is temporarily unavailable."
            ) from None
        if not reserved:
            raise AppError(503, "NAVIGATION_BUSY", "Navigation session capacity is reached.")

    async def _acquire_session_lock(self, ident, *, wait_on_busy=True):
        token = secrets.token_urlsafe(24)
        key = self._lock_key(ident)
        deadline = monotonic() + 10
        while monotonic() < deadline:
            try:
                if await self.redis.set(key, token, nx=True, px=30_000):
                    return key, token
            except RedisError:
                raise AppError(
                    503, "NAVIGATION_STORE_UNAVAILABLE", "Navigation is temporarily unavailable."
                ) from None
            if not wait_on_busy:
                raise AppError(
                    409, "NAVIGATION_NOT_REROUTABLE", "A navigation operation is already running."
                )
            await asyncio.sleep(0.05)
        raise AppError(503, "NAVIGATION_BUSY", "Navigation session is busy; retry shortly.")

    async def _renew_session_lock(self, key, token):
        script = "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('PEXPIRE', KEYS[1], ARGV[2]) else return 0 end"
        return await self.redis.eval(script, 1, key, token, 30_000)

    async def _save_locked(self, session, key, token):
        script = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
redis.call('SET', KEYS[2], ARGV[2], 'EX', ARGV[3])
if ARGV[4] == 'terminal' then redis.call('ZREM', KEYS[3], ARGV[5])
else redis.call('ZADD', KEYS[3], ARGV[6], ARGV[5]) end
return 1
"""
        now = time()
        if session.status in {"ARRIVED", "CANCELLED", "EXPIRED"}:
            ttl, kind, expires = 300, "terminal", now
        else:
            absolute = max(1, int(session.created.timestamp() + self._max_lifetime() - now))
            ttl, kind = min(self._idle_ttl(), absolute), "active"
            expires = now + ttl
        try:
            saved = await self.redis.eval(
                script,
                3,
                key,
                self._session_key(session.id),
                self._active_key(),
                token,
                self._snapshot(session),
                ttl,
                kind,
                str(session.id),
                expires,
            )
        except RedisError:
            raise AppError(
                503, "NAVIGATION_STORE_UNAVAILABLE", "Navigation is temporarily unavailable."
            ) from None
        if not saved:
            raise AppError(
                503, "NAVIGATION_LOCK_LOST", "Navigation update was not saved; retry safely."
            )

    @asynccontextmanager
    async def transaction(self, ident, owner, token, *, restore_graph=False, wait_on_busy=True):
        """Reload, serialize, and fence one session operation through Redis."""
        if self.redis is None:
            yield
            return
        try:
            ident = UUID(str(ident))
        except ValueError:
            raise AppError(
                404, "NAVIGATION_SESSION_NOT_FOUND", "Navigation session is unavailable."
            ) from None
        lock_key, lock_token = await self._acquire_session_lock(ident, wait_on_busy=wait_on_busy)
        lost = asyncio.Event()
        stop = asyncio.Event()

        async def renew():
            while not stop.is_set():
                try:
                    await asyncio.wait_for(stop.wait(), timeout=10)
                    return
                except TimeoutError:
                    try:
                        if not await self._renew_session_lock(lock_key, lock_token):
                            lost.set()
                            return
                    except RedisError:
                        lost.set()
                        return

        heartbeat = asyncio.create_task(renew())
        yielded = False
        try:
            try:
                raw = await self.redis.get(self._session_key(ident))
            except RedisError:
                raise AppError(
                    503, "NAVIGATION_STORE_UNAVAILABLE", "Navigation is temporarily unavailable."
                ) from None
            if raw is None:
                raise AppError(
                    404, "NAVIGATION_SESSION_NOT_FOUND", "Navigation session is unavailable."
                )
            session = self._restore(raw)
            self.sessions[ident] = session
            self._get(ident, owner, token)
            if restore_graph and hasattr(self.routing, "_navigation_graph"):
                dataset = session.route.get("dataset_id")
                if dataset:
                    try:
                        session.exposure_graph = (
                            await self.routing.graphs.get(
                                (session.request.study_area, dataset, "pura-v1"),
                                3600,
                                lambda: self.routing._navigation_graph(
                                    dataset, session.request.study_area
                                ),
                            )
                        ).data
                    except (AppError, ValueError, KeyError):
                        session.exposure_graph = None
            yielded = True
            try:
                yield
            finally:
                if lost.is_set():
                    self.sessions.pop(ident, None)
                    raise AppError(
                        503,
                        "NAVIGATION_LOCK_LOST",
                        "Navigation update was not saved; retry safely.",
                    )
                current = self.sessions.get(ident)
                if current is not None:
                    try:
                        await self._save_locked(current, lock_key, lock_token)
                    except AppError:
                        self.sessions.pop(ident, None)
                        raise
        finally:
            stop.set()
            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
            release = "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) else return 0 end"
            try:
                await self.redis.eval(release, 1, lock_key, lock_token)
            except RedisError:
                if yielded:
                    self.sessions.pop(ident, None)

    def _expired(self, session):
        if (datetime.now(UTC) - session.created).total_seconds() > self._max_lifetime():
            session.status = "EXPIRED"
        return session.status == "EXPIRED"

    def _get(self, ident, owner, token):
        try:
            ident = UUID(str(ident))
        except ValueError:
            raise AppError(
                404, "NAVIGATION_SESSION_NOT_FOUND", "Navigation session is unavailable."
            ) from None
        session = self.sessions.get(ident)
        if session and self._expired(session):
            self.sessions.pop(ident, None)
            session = None
        if not session:
            raise AppError(
                404, "NAVIGATION_SESSION_NOT_FOUND", "Navigation session is unavailable."
            )
        if session.owner is not None:
            if owner != session.owner:
                raise AppError(
                    404, "NAVIGATION_SESSION_NOT_FOUND", "Navigation session is unavailable."
                )
        elif not token or not secrets.compare_digest(
            hashlib.sha256(token.encode()).hexdigest(), session.token
        ):
            raise AppError(
                404, "NAVIGATION_SESSION_NOT_FOUND", "Navigation session is unavailable."
            )
        return session

    async def start(self, request: Start, owner=None):
        if self.redis is None:
            for ident, session in list(self.sessions.items()):
                if self._expired(session):
                    self.sessions.pop(ident, None)
            if len(self.sessions) >= getattr(self.settings, "NAVIGATION_SESSION_CAPACITY", 256):
                raise AppError(503, "NAVIGATION_BUSY", "Navigation session capacity is reached.")
        ident, token = uuid4(), secrets.token_urlsafe(32)
        if self.redis is not None:
            await self._reserve_capacity(ident)
        departure = request.departure_time or datetime.now(UTC)
        payload = request.model_dump()
        payload["departure_time"] = departure
        try:
            route = await self.routing.pura(PuraJourney(**payload), None)
            session = Session(
                ident,
                hashlib.sha256(token.encode()).hexdigest(),
                owner,
                request,
                route,
                datetime.now(UTC),
            )
            session.forecast_fingerprint = route.get("forecast_timeline_fingerprint")
            if hasattr(self.routing, "navigation_exposure_context"):
                try:
                    context = await self.routing.navigation_exposure_context(request, route)
                    if context is not None:
                        session.exposure_graph, session.exposure_timeline = context
                        session.forecast_fingerprint = session.exposure_timeline.fingerprint
                except (AppError, ValueError, KeyError):
                    session.forecast_status = "exposure_context_unavailable"
            if self.redis is not None:
                await self._persist_new(session)
        except BaseException:
            if self.redis is not None:
                try:
                    await self.redis.delete(self._session_key(ident))
                    await self.redis.zrem(self._active_key(), str(ident))
                except RedisError:
                    pass
            raise
        self.sessions[ident] = session
        return self._state(
            session, include_secret=owner is None, access_token=token if owner is None else None
        )

    def _state(self, session, *, include_secret=False, access_token=None):
        route = session.route["route"]
        instructions = self.instructions_for(session)
        remaining_distance = route["distance_m"] * (1 - session.progress)
        speed = (session.request.preferences.walking_speed_kmh or 4.0) / 3.6
        remaining_duration = remaining_distance / speed
        travelled = session.progress * route["distance_m"]
        pending = [part for part in instructions if part["distance_m"] > travelled]
        result = {
            "session_id": str(session.id),
            "status": session.status,
            "state_revision": session.state_revision,
            "route_revision": session.revision,
            "route": route,
            "remaining_distance_m": remaining_distance,
            "remaining_duration_seconds": remaining_duration,
            "estimated_arrival_time": (
                datetime.now(UTC) + timedelta(seconds=remaining_duration)
            ).isoformat()
            if session.status == "ACTIVE"
            else None,
            "accepted_observation_at": session.last_observed.isoformat()
            if session.last_observed
            else None,
            "progress_percent": round(session.progress * 100, 2),
            "latest_match": session.latest,
            "uncertainty": route["uncertainty"],
            "retention": "Ephemeral session; raw GPS is not persisted.",
            "instructions": instructions,
            "current_instruction": next(
                (part for part in reversed(instructions) if part["distance_m"] <= travelled), None
            ),
            "next_instruction": pending[0] if pending else None,
            "distance_to_next_instruction_m": max(0, pending[0]["distance_m"] - travelled)
            if pending
            else 0,
            "rerouting_status": session.reroute_status,
            "forecast_status": session.forecast_status,
            "forecast_timeline_fingerprint": session.forecast_fingerprint,
            "accumulated_exposure": session.exposure.summary(),
            "remaining_predicted_exposure": self._remaining_exposure(session),
            "exposure_limitations": "Forecast-based EHES and concentration-time proxies; not measured personal or inhaled dose.",
        }
        if include_secret:
            result["session_access_token"] = access_token
        return result

    def _weights(self):
        return Weights(
            thermal=getattr(self.settings, "RISK_THERMAL_WEIGHT", 0.60),
            solar=getattr(self.settings, "RISK_SOLAR_WEIGHT", 0.25),
            geography=getattr(self.settings, "RISK_GEOGRAPHY_WEIGHT", 0.15),
        )

    def _remaining_exposure(self, session):
        if session.status in {"ARRIVED", "CANCELLED", "EXPIRED"}:
            return None
        if session.exposure_graph is None or session.exposure_timeline is None:
            return None
        speed = (session.request.preferences.walking_speed_kmh or 4.0) / 3.6
        try:
            return remaining(
                session.exposure_graph,
                session.route["route"],
                session.exposure.previous,
                datetime.now(UTC),
                speed,
                session.exposure_timeline,
                self._weights(),
            )
        except (KeyError, ValueError):
            return None

    def instructions_for(self, session):
        geometry = session.route["route"]["geometry"]
        coords = geometry.get("coordinates", [])
        if geometry.get("type") != "LineString" or len(coords) < 2:
            return []
        result = [
            {
                "id": f"{session.revision}-start",
                "type": "START",
                "text": "Start on the planned pedestrian route.",
                "coordinate": coords[0],
                "distance_m": 0,
            }
        ]
        travelled = 0.0
        for index, (a, b, c) in enumerate(zip(coords, coords[1:], coords[2:], strict=False), 1):
            travelled += WGS84.inv(*a, *b)[2]
            incoming, outgoing = WGS84.inv(*a, *b)[0], WGS84.inv(*b, *c)[0]
            delta = (outgoing - incoming + 540) % 360 - 180
            if abs(delta) >= 45:
                kind = "TURN_RIGHT" if delta > 0 else "TURN_LEFT"
                result.append(
                    {
                        "id": f"{session.revision}-{index}",
                        "type": kind,
                        "text": "Turn right." if delta > 0 else "Turn left.",
                        "coordinate": b,
                        "distance_m": travelled,
                    }
                )
        result.append(
            {
                "id": f"{session.revision}-arrive",
                "type": "ARRIVE",
                "text": "Arrive at your destination.",
                "coordinate": coords[-1],
                "distance_m": session.route["route"]["distance_m"],
            }
        )
        return result

    def state(self, ident, owner, token):
        return self._state(self._get(ident, owner, token))

    async def transition(self, ident, owner, token, target):
        session = self._get(ident, owner, token)
        async with session.lock:
            allowed = {
                "ACTIVE": {"PAUSED", "CANCELLED"},
                "PAUSED": {"ACTIVE", "CANCELLED"},
                "REROUTING": {"CANCELLED"},
            }
            if target not in allowed.get(session.status, set()):
                raise AppError(
                    409, "INVALID_NAVIGATION_TRANSITION", "Navigation state cannot change this way."
                )
            session.status = target
            session.state_revision += 1
            now = datetime.now(UTC)
            if target == "PAUSED":
                session.exposure_pause_at = now
            elif session.exposure_pause_at is not None:
                session.exposure.record(now, (None, None, None), "paused", None)
                session.exposure.previous = None
                session.exposure_pause_at = None
                session.reliable_match = None
                session.reliable_observed = None
                session.reliable_progress = None
            elif target == "CANCELLED":
                session.exposure.record(
                    now, (None, None, None), "terminated_without_observation", None
                )
            session.off_route_count = 0
            session.off_route_since = None
            if target == "CANCELLED":
                session.operation = None
            return self._state(session)

    async def reroute(self, ident, owner, token, reason="manual"):
        session = self._get(ident, owner, token)
        async with session.lock:
            if session.status not in {"ACTIVE", "PAUSED"} or session.operation is not None:
                raise AppError(409, "NAVIGATION_NOT_REROUTABLE", "Navigation cannot be rerouted.")
            if (
                not session.latest
                or session.latest["quality"] == "poor"
                or session.latest.get("ambiguous")
            ):
                raise AppError(
                    422, "REROUTE_LOCATION_UNAVAILABLE", "A reliable matched location is required."
                )
            point = Point(**session.latest["matched_coordinate"])
            request = session.request.model_copy(
                update={"origin": point, "departure_time": datetime.now(UTC)}
            )
            operation = object()
            session.operation = operation
            revision = session.revision
            session.status = "REROUTING"
            session.reroute_status = "running"
        try:
            replacement = await self.routing.pura(PuraJourney(**request.model_dump()), None)
            context = None
            if hasattr(self.routing, "navigation_exposure_context"):
                try:
                    context = await self.routing.navigation_exposure_context(request, replacement)
                except (AppError, ValueError, KeyError):
                    pass
        except BaseException as exc:
            async with session.lock:
                if session.operation is operation:
                    session.operation = None
                    if session.status == "REROUTING":
                        session.status = "ACTIVE"
                    session.reroute_status = "failed:" + (
                        exc.code if isinstance(exc, AppError) else type(exc).__name__
                    )
            if reason == "automatic_deviation" and isinstance(exc, AppError):
                return self._state(session)
            raise
        async with session.lock:
            if (
                session.operation is not operation
                or session.status != "REROUTING"
                or self._expired(session)
                or session.revision != revision
            ):
                session.reroute_status = "stale_result"
                raise AppError(409, "STALE_REROUTE", "Navigation changed during rerouting.")
            session.route, session.request, session.revision, session.progress = (
                replacement,
                request,
                revision + 1,
                0.0,
            )
            session.state_revision += 1
            session.operation = None
            session.status = "ACTIVE"
            session.off_route_count = 0
            session.off_route_since = None
            session.reroute_status = "replaced"
            session.latest["rerouting_reason"] = reason
            session.exposure.previous = None
            session.reliable_match = None
            session.reliable_observed = None
            session.reliable_progress = None
            if context is not None:
                session.exposure_graph, session.exposure_timeline = context
                session.forecast_fingerprint = context[1].fingerprint
            else:
                session.exposure_timeline = None
            return self._state(session)

    async def location(self, ident, owner, token, item: Location):
        session = self._get(ident, owner, token)
        async with session.lock:
            result, should_reroute = await self._accept_location(session, item)
        if should_reroute:
            if session.operation is not None:
                session.reroute_status = "busy"
                return self._state(session)
            return await self.reroute(ident, owner, token, "automatic_deviation")
        if (
            result["status"] == "ACTIVE"
            and result["latest_match"]
            and result["latest_match"]["deviation"] == "ON_ROUTE"
        ):
            return await self._refresh_environment(session)
        return result

    async def _refresh_environment(self, session):
        async with session.lock:
            interval = getattr(self.settings, "NAVIGATION_FORECAST_REFRESH_SECONDS", 600)
            if (
                session.status != "ACTIVE"
                or session.operation is not None
                or monotonic() - session.last_forecast_check < interval
            ):
                return self._state(session)
            session.last_forecast_check = monotonic()
            if (
                not session.latest
                or session.latest["quality"] != "good"
                or session.latest.get("ambiguous")
            ):
                session.forecast_status = "location_unavailable"
                return self._state(session)
            operation = object()
            session.operation = operation
            revision = session.revision
            observed = session.last_observed
            route, request, latest = session.route, session.request, session.latest.copy()
        try:
            if latest.get("edge_id") is None and hasattr(self.routing, "match_location"):
                point = Point(**latest["matched_coordinate"])
                choices = await self.routing.match_location(request.study_area, point)
                planned = {part["edge_id"] for part in route["route"].get("traversals", [])}
                selected = next((part for part in choices if str(part[0].id) in planned), None)
                if selected is not None and selected[3] <= 20:
                    latest.update(edge_id=str(selected[0].id), fraction=selected[1])
            evaluation = await self.routing.evaluate_environmental_adaptation(
                request, route, latest, session.forecast_fingerprint
            )
        except Exception as exc:
            evaluation = {
                "status": "unavailable:"
                + (exc.code if isinstance(exc, AppError) else type(exc).__name__)
            }
        async with session.lock:
            if session.operation is not operation:
                return self._state(session)
            session.operation = None
            if (
                session.status != "ACTIVE"
                or self._expired(session)
                or session.revision != revision
                or session.last_observed != observed
            ):
                session.forecast_status = "stale_result"
                return self._state(session)
            session.forecast_status = evaluation["status"]
            session.forecast_fingerprint = evaluation.get(
                "forecast_timeline_fingerprint", session.forecast_fingerprint
            )
            if evaluation.get("_navigation_timeline") is not None:
                session.exposure_timeline = evaluation["_navigation_timeline"]
                session.exposure.previous = None
                session.reliable_match = None
                session.reliable_observed = None
                session.reliable_progress = None
            if evaluation["status"] == "replace":
                session.route = evaluation["replacement"]
                session.request = request.model_copy(
                    update={
                        "origin": Point(**latest["matched_coordinate"]),
                        "departure_time": datetime.now(UTC),
                    }
                )
                session.revision += 1
                session.state_revision += 1
                session.progress = 0.0
                session.reroute_status = "replaced"
                session.latest["rerouting_reason"] = "environmental_adaptation"
                session.off_route_count = 0
                session.off_route_since = None
                session.exposure.previous = None
            return self._state(session)

    async def _accept_location(self, session, item: Location):
        if session.status != "ACTIVE":
            raise AppError(
                409, "NAVIGATION_NOT_ACTIVE", "Resume navigation before submitting locations."
            )
        now = datetime.now(UTC)
        if item.observed_at > now + timedelta(minutes=2):
            raise AppError(422, "FUTURE_LOCATION", "Location timestamp is too far in the future.")
        if now - item.observed_at > timedelta(minutes=5):
            raise AppError(422, "STALE_LOCATION", "Location timestamp is too old.")
        if item.sequence is not None and item.sequence == session.last_sequence:
            return self._state(session), False
        if (
            item.sequence is not None
            and session.last_sequence is not None
            and item.sequence < session.last_sequence
        ):
            raise AppError(409, "OUT_OF_ORDER_LOCATION", "Location sequence must increase.")
        if session.last_observed and item.observed_at <= session.last_observed:
            raise AppError(409, "OUT_OF_ORDER_LOCATION", "Location observations must be ordered.")
        previous_match, previous_time = session.reliable_match, session.reliable_observed
        coords = session.route["route"]["geometry"].get("coordinates", [])
        if len(coords) < 2 or session.route["route"]["geometry"]["type"] != "LineString":
            raise AppError(409, "NAVIGATION_ROUTE_EMPTY", "The route has no walkable geometry.")
        elapsed = (item.observed_at - previous_time).total_seconds() if previous_time else None
        fresh_context = elapsed is not None and elapsed <= 30
        projected = project_route(
            coords,
            item.longitude,
            item.latitude,
            session.reliable_progress if fresh_context else None,
            min(500.0, 3.0 * elapsed + 50.0) if fresh_context else None,
        )
        if projected is None:
            raise AppError(409, "NAVIGATION_ROUTE_EMPTY", "The route has no walkable geometry.")
        snap_distance, candidate, snapped, route_reachable = projected
        if (
            item.accuracy_m <= 50
            and route_reachable
            and snap_distance
            <= getattr(self.settings, "NAVIGATION_OFF_ROUTE_DISTANCE_METERS", 30) + item.accuracy_m
        ):
            session.progress = max(session.progress - 0.03, candidate)
        threshold = (
            getattr(self.settings, "NAVIGATION_OFF_ROUTE_DISTANCE_METERS", 30) + item.accuracy_m
        )
        session.latest = {
            "matched_coordinate": {"longitude": snapped[0], "latitude": snapped[1]},
            "snapping_distance_m": snap_distance,
            "quality": "good"
            if item.accuracy_m <= 20
            else "degraded"
            if item.accuracy_m <= 50
            else "poor",
            "deviation": "ON_ROUTE",
            "matching_method": "route_constrained",
            "ambiguous": False,
            "eligible": item.accuracy_m <= 50 and route_reachable,
            "reported_accuracy_m": item.accuracy_m,
        }
        if (
            (snap_distance > threshold or not route_reachable)
            and item.accuracy_m <= 50
            and hasattr(self.routing, "match_location")
        ):
            choices = await self.routing.match_location(
                session.request.study_area,
                Point(latitude=item.latitude, longitude=item.longitude),
                {
                    "coordinate": (
                        previous_match["matched_coordinate"]["longitude"],
                        previous_match["matched_coordinate"]["latitude"],
                    )
                    if previous_match and fresh_context
                    else None,
                    "edge_id": previous_match.get("edge_id")
                    if previous_match and fresh_context
                    else None,
                    "fraction": previous_match.get("fraction")
                    if previous_match and fresh_context
                    else None,
                    "elapsed_seconds": elapsed if fresh_context else None,
                    "dataset_id": session.route.get("dataset_id"),
                },
            )
            if choices:
                edge, fraction, matched, graph_distance = choices[0]
                if graph_distance + 5 < snap_distance or not route_reachable:
                    session.latest.update(
                        matched_coordinate={"longitude": matched[0], "latitude": matched[1]},
                        snapping_distance_m=graph_distance,
                        edge_id=str(edge.id),
                        fraction=fraction,
                        matching_method="graph_wide",
                        ambiguous=len(choices) > 1 and abs(choices[1][3] - graph_distance) < 5,
                    )
                    if not session.latest["ambiguous"]:
                        session.latest["eligible"] = True
        reliable_deviation = (
            (snap_distance > threshold or not route_reachable)
            and session.latest["matching_method"] == "graph_wide"
            and session.latest["eligible"]
            and not session.latest["ambiguous"]
            and item.accuracy_m <= 20
        )
        if reliable_deviation:
            session.off_route_count += 1
            session.off_route_since = session.off_route_since or item.observed_at
            confirmed = session.off_route_count >= getattr(
                self.settings, "NAVIGATION_OFF_ROUTE_CONFIRMATIONS", 3
            ) and (item.observed_at - session.off_route_since).total_seconds() >= getattr(
                self.settings, "NAVIGATION_OFF_ROUTE_MIN_SECONDS", 10
            )
            session.latest["deviation"] = "OFF_ROUTE" if confirmed else "POSSIBLY_OFF_ROUTE"
        else:
            session.off_route_count = 0
            session.off_route_since = None
            confirmed = False
            if snap_distance > threshold or not route_reachable:
                session.latest["deviation"] = "LOCATION_UNCERTAIN"
        session.last_sequence, session.last_observed = item.sequence, item.observed_at
        session.state_revision += 1
        self._account_location(session, item)
        if (
            session.latest["quality"] == "good"
            and session.latest["eligible"]
            and not session.latest["ambiguous"]
        ):
            session.reliable_match = session.latest.copy()
            session.reliable_observed = item.observed_at
            if session.latest["matching_method"] == "route_constrained":
                session.reliable_progress = candidate
        if (
            session.progress >= 0.98
            and candidate >= 0.98
            and session.latest["deviation"] == "ON_ROUTE"
            and session.latest["eligible"]
            and item.accuracy_m <= 20
            and snap_distance <= max(10, item.accuracy_m)
        ):
            session.status = "ARRIVED"
            confirmed = False
        cooldown = getattr(self.settings, "NAVIGATION_REROUTE_COOLDOWN_SECONDS", 30)
        should_reroute = confirmed and monotonic() - session.last_reroute_attempt >= cooldown
        if should_reroute:
            session.last_reroute_attempt = monotonic()
        elif confirmed:
            session.reroute_status = "cooldown"
        return self._state(session), should_reroute

    def _account_location(self, session, item):
        accounting = session.exposure
        graph, timeline = session.exposure_graph, session.exposure_timeline
        current = None
        if graph is not None and item.accuracy_m <= 20 and not session.latest.get("ambiguous"):
            try:
                current = route_match(
                    graph,
                    session.route["route"],
                    Point(latitude=item.latitude, longitude=item.longitude),
                    item.accuracy_m,
                )
            except (KeyError, ValueError):
                current = None
        if accounting.cursor is None:
            accounting.cursor, accounting.previous = item.observed_at, current
            if current is not None and session.latest["matching_method"] == "route_constrained":
                session.latest.update(edge_id=current.edge_id, fraction=current.fraction)
            return
        seconds = (item.observed_at - accounting.cursor).total_seconds()
        values, reason = (None, None, None), "unreliable_or_unsupported_match"
        if seconds > getattr(self.settings, "NAVIGATION_EXPOSURE_MAX_GAP_SECONDS", 30):
            reason = "observation_gap"
        elif current is not None and accounting.previous is not None and timeline is not None:
            route = session.route["route"]
            previous = accounting.previous
            parts = interval_parts(graph, route, previous, current)
            if parts is not None:
                length = sum(part.length for part in parts)
                if length <= max(item.accuracy_m, 3) and previous.edge_id == current.edge_id:
                    edge = graph.edges[UUID(current.edge_id)]
                    parts = [Traversal(edge, 0, 1)]
                    values, reason = estimate(
                        parts, accounting.cursor, seconds, timeline, self._weights()
                    )
                    reason = "stationary"
                elif parts and length / seconds <= 4.0:
                    values, reason = estimate(
                        parts, accounting.cursor, seconds, timeline, self._weights()
                    )
                else:
                    reason = "implausible_or_ambiguous_movement"
            else:
                reason = "disconnected_or_reverse_movement"
        if any(value is None for value in values) and reason in {"moving", "stationary"}:
            reason = "missing_environment"
        accounting.record(
            item.observed_at, values, reason, timeline.fingerprint if timeline else None
        )
        accounting.previous = current
        if current is not None and session.latest["matching_method"] == "route_constrained":
            session.latest.update(edge_id=current.edge_id, fraction=current.fraction)
