from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request

from app.api.dependencies.auth import Principal, optional_user
from app.core.exceptions import AppError, error_docs
from app.schemas.navigation import Location, Start

OptionalUser = Annotated[Principal | None, Depends(optional_user)]
GuestToken = Annotated[str | None, Header(alias="X-Navigation-Token")]
router = APIRouter(
    prefix="/navigation",
    tags=["live navigation"],
    responses=error_docs(401, 404, 409, 422, 429, 503),
)


async def allow(request: Request):
    await request.app.state.routing_limits.check(request, "navigation", 60)


def owner(principal):
    return principal.user.id if principal else None


@router.get("/status")
async def status(request: Request):
    shared = request.app.state.redis is not None
    return {
        "available": True,
        "storage": "redis_ephemeral_shared" if shared else "process_memory_single_worker_required",
        "raw_gps_persisted": False,
        "multi_worker_supported": shared,
    }


@router.post("/sessions", dependencies=[Depends(allow)])
async def start(request: Request, data: Start, principal: OptionalUser):
    return await request.app.state.navigation.start(data, owner(principal))


@router.get("/sessions/{session_id}")
async def get(
    request: Request, session_id: UUID, principal: OptionalUser, token: GuestToken = None
):
    async with request.app.state.navigation.transaction(
        session_id, owner(principal), token, restore_graph=True
    ):
        return request.app.state.navigation.state(session_id, owner(principal), token)


@router.post("/sessions/{session_id}/location", dependencies=[Depends(allow)])
async def location(
    request: Request,
    session_id: UUID,
    data: Location,
    principal: OptionalUser,
    token: GuestToken = None,
):
    async with request.app.state.navigation.transaction(
        session_id, owner(principal), token, restore_graph=True
    ):
        return await request.app.state.navigation.location(
            session_id, owner(principal), token, data
        )


@router.post("/sessions/{session_id}/{action}")
async def transition(
    request: Request,
    session_id: UUID,
    action: str,
    principal: OptionalUser,
    token: GuestToken = None,
):
    states = {"pause": "PAUSED", "resume": "ACTIVE", "end": "CANCELLED"}
    async with request.app.state.navigation.transaction(
        session_id,
        owner(principal),
        token,
        restore_graph=action == "reroute",
        wait_on_busy=action != "reroute",
    ):
        if action == "reroute":
            return await request.app.state.navigation.reroute(session_id, owner(principal), token)
        if action not in states:
            raise AppError(
                404, "NAVIGATION_OPERATION_NOT_FOUND", "Navigation operation is unavailable."
            )
        return await request.app.state.navigation.transition(
            session_id, owner(principal), token, states[action]
        )


@router.get("/sessions/{session_id}/instructions")
async def instructions(
    request: Request, session_id: UUID, principal: OptionalUser, token: GuestToken = None
):
    async with request.app.state.navigation.transaction(session_id, owner(principal), token):
        state = request.app.state.navigation.state(session_id, owner(principal), token)
        return {
            "route_revision": state["route_revision"],
            "current": "Continue on the planned pedestrian route.",
            "next": "Arrive at your destination.",
            "distance_to_next_m": state["remaining_distance_m"],
        }
