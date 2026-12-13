from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request

from app.ai.dataset import UNITS
from app.ai.registry import public
from app.api.v1.endpoints.environment import limit_environment
from app.core.exceptions import AppError, error_docs
from app.schemas.predictions import BatchRequest, Prediction, PredictionRequest


async def enabled(request: Request):
    if not request.app.state.settings.ML_ENABLED:
        raise AppError(503, "PREDICTIONS_DISABLED", "The research prediction service is disabled.")


router = APIRouter(
    tags=["GeoAI research"],
    dependencies=[Depends(enabled), Depends(limit_environment)],
    responses=error_docs(404, 422, 429, 503),
)


@router.get("/ai/models")
async def models(request: Request):
    return [public(card) for card in await request.app.state.predictions.cards()]


@router.get("/ai/models/{model_id}")
async def model(request: Request, model_id: Annotated[str, Path(pattern=r"^[a-f0-9]{64}$")]):
    result = next(
        (card for card in await request.app.state.predictions.cards() if card["id"] == model_id),
        None,
    )
    if result is None:
        raise AppError(404, "MODEL_NOT_FOUND", "No matching research model.")
    return public(result)


@router.get("/ai/status")
async def status(request: Request):
    cards = await request.app.state.predictions.cards()
    return {
        "targets": UNITS,
        "approved_targets": sorted(
            {card["target"] for card in cards if card["status"] == "approved"}
        ),
        "routing_integration": "unchanged_static_baseline",
        "open_aq_configured": request.app.state.environment.status().openaq == "configured",
    }


@router.post("/environment/predict", response_model=Prediction)
async def predict(request: Request, data: PredictionRequest):
    return (await execute(request, [data.location], data))[0]


@router.post("/environment/predict/batch", response_model=list[Prediction])
async def batch(request: Request, data: BatchRequest):
    return await execute(request, data.locations, data)


async def execute(request, points, data):
    if len(points) > request.app.state.settings.ML_MAX_INFERENCE_BATCH_SIZE:
        raise AppError(
            422, "PREDICTION_BATCH_LIMIT", "The prediction batch exceeds the configured limit."
        )
    if data.initialized_at is not None and data.initialized_at > data.valid_at:
        raise AppError(
            422, "INVALID_FORECAST_TIME", "Initialization must precede the valid timestamp."
        )
    return await request.app.state.predictions.predict_many(points, data)
