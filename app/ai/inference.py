import asyncio
from datetime import UTC, datetime, timedelta
from math import isfinite

import anyio
from pyproj import Geod

from app.ai.dataset import ONLINE_FEATURES, UNITS, at_valid_time, feature_vector
from app.ai.registry import catalog, load, public
from app.providers.environment_http import ProviderError
from app.services.environment import EnvironmentCache
from app.services.risk.heat_index import heat_index

GEODESIC = Geod(ellps="WGS84")


def eligible(card, point, valid):
    domain = card["domain"]
    return valid.month in domain["evaluated_months"] and any(
        GEODESIC.inv(point.longitude, point.latitude, lon, lat)[2] <= 75
        for lat, lon in domain["evaluated_points"]
    )


def evaluate_artifact(card, artifact, features):
    values = [features.get(name) for name in card["features"]]
    if any(value is None or not isfinite(value) for value in values):
        return None, "insufficient_features"
    if any(
        not low - 1e-8 <= value <= high + 1e-8
        for value, low, high in zip(
            values, card["domain"]["feature_min"], card["domain"]["feature_max"], strict=True
        )
    ):
        return None, "outside_evaluated_domain"
    model = artifact["model"]
    if model["kind"] == "ridge":
        prediction = model["intercept"] + sum(
            c * x for c, x in zip(model["coefficients"], values, strict=True)
        )
    elif model["kind"] == "random_forest" and 1 <= len(model["trees"]) <= 64:
        leaves = []
        for tree in model["trees"]:
            node = 0
            for _ in range(10):
                left = tree["left"][node]
                if left == -1:
                    leaves.append(tree["value"][node])
                    break
                feature = tree["feature"][node]
                if not 0 <= feature < len(values):
                    raise ValueError("Invalid model feature index.")
                node = left if values[feature] <= tree["threshold"][node] else tree["right"][node]
                if not 0 <= node < len(tree["value"]):
                    raise ValueError("Invalid model node index.")
            else:
                raise ValueError("Invalid model depth.")
        prediction = sum(leaves) / len(leaves)
    else:
        raise ValueError("Unsupported model artifact.")
    radius = card["interval"]["radius"]
    if not isfinite(prediction) or not isfinite(radius) or radius < 0:
        raise ValueError("Invalid forecast output.")
    if card["target"] in {"pm25", "pm10"} and prediction < 0:
        return None, "outside_evaluated_domain"
    return prediction, "experimental"


class PredictionService:
    def __init__(self, settings, environment):
        self.settings = settings
        self.environment = environment
        self.registry = EnvironmentCache(8, 0)

    async def cards(self):
        async def list_cards():
            return await anyio.to_thread.run_sync(catalog, self.settings.ML_MODEL_DIRECTORY)

        return (await self.registry.get("catalog", 60, list_cards)).data

    async def archived_forecasts(self, locations, run):
        run = run.astimezone(UTC)
        key = ("geoai_single_run", run, tuple((p.latitude, p.longitude) for p in locations))

        async def fetch():
            return await self.environment.meteo.series("single_run", locations, run=run)

        cached = await self.environment.cache.get(
            key, self.settings.WEATHER_FORECAST_CACHE_TTL_SECONDS, fetch
        )
        if cached.freshness == "stale":
            raise ProviderError("STALE_FORECAST")
        return cached.data

    async def baseline(self, point, target, at, run):
        field = {"pm25": "pm2_5", "pm10": "pm10", "air_temperature": "temperature_2m"}.get(target)
        product = "air_quality" if target in {"pm25", "pm10"} else "weather"
        if target == "land_surface_temperature":
            return None
        try:
            if run is not None and product == "weather":
                (result,) = await self.archived_forecasts([point], run)
            else:
                delta = at - datetime.now(UTC)
                if not timedelta(minutes=-30) <= delta <= timedelta(hours=70) or run is not None:
                    return None
                cached = await self.environment.series(
                    product,
                    point,
                    current=delta <= timedelta(minutes=15),
                    hours=min(72, max(1, int(delta.total_seconds() // 3600) + 3)),
                )
                if cached.freshness == "stale":
                    return None
                result = cached.data
            index = min(
                range(len(result.valid_times)), key=lambda i: abs(at - result.valid_times[i])
            )
            valid = result.valid_times[index]
            if abs((at - valid).total_seconds()) > 1800:
                return None

            def val(key):
                return result.parameters[key].values[index] if key in result.parameters else None

            if target == "heat_index":
                quantity = heat_index(val("temperature_2m"), val("relative_humidity_2m"))[
                    "heat_index_c"
                ]
                classification = "DETERMINISTIC_DERIVED"
            else:
                quantity, classification = val(field), result.source.classification
            return {
                "value": quantity,
                "unit": UNITS[target],
                "classification": classification,
                "valid_at": valid,
                "source": result.source.model_dump(mode="json"),
            }
        except (ProviderError, ValueError):
            return None

    async def predict_many(self, points, request):
        # Reject unsupported requests before provider calls and share repeated locations.
        cards = await self.cards()
        candidate = next(
            (
                card
                for card in cards
                if card["status"] == "approved"
                and card["target"] == request.parameter
                and (not request.model_id or card["id"] == request.model_id)
            ),
            None,
        )
        artifact = None
        if candidate and candidate["features"] == list(ONLINE_FEATURES):
            try:
                candidate, artifact = await anyio.to_thread.run_sync(
                    load, self.settings.ML_MODEL_DIRECTORY, candidate["id"]
                )
                if (
                    candidate["status"] != "approved"
                    or not candidate["eligible_for_approval"]
                    or candidate["approval_blockers"]
                ):
                    artifact = None
            except (OSError, ValueError, KeyError, TypeError):
                artifact = None
        unique = {(point.latitude, point.longitude): point for point in points}
        models = {}
        at = request.valid_at.astimezone(UTC)
        run = request.initialized_at
        if artifact and run is not None and run <= at and at - run <= timedelta(hours=168):
            supported = [point for point in unique.values() if eligible(candidate, point, at)]
            for i in range(0, len(supported), 5):
                batch = supported[i : i + 5]
                try:
                    series = await self.archived_forecasts(batch, run)
                    for point, series_item in zip(batch, series, strict=True):
                        sample = at_valid_time(series_item, at)
                        if sample is None:
                            continue
                        aligned, index, source_times = sample
                        values = feature_vector(aligned, index)
                        number, status = evaluate_artifact(candidate, artifact, values)
                        models[point.latitude, point.longitude] = (
                            number,
                            status,
                            {
                                "source": series_item.source.model_dump(mode="json"),
                                "source_valid_times": source_times,
                                "provider_grid_point": series_item.source_point.model_dump()
                                if series_item.source_point
                                else None,
                            },
                        )
                except (ProviderError, ValueError, KeyError, TypeError, IndexError, OverflowError):
                    continue

        async def one(point, key):
            number, status, provenance = models.get(
                key,
                (
                    None,
                    "model_unavailable"
                    if not artifact
                    else "outside_evaluated_domain"
                    if not eligible(candidate, point, at)
                    else "insufficient_features",
                    None,
                ),
            )
            baseline = (
                await self.baseline(point, request.parameter, at, run)
                if request.include_baseline and number is None
                else None
            )
            interval = None
            if number is not None:
                spec = candidate["interval"]
                interval = {
                    "value": number,
                    "unit": UNITS[request.parameter],
                    "lower_bound": number - spec["radius"],
                    "upper_bound": number + spec["radius"],
                    "nominal_interval_coverage": spec["nominal_coverage"],
                    "method": spec["method"],
                }
            return {
                "status": "regional_baseline"
                if baseline and baseline["value"] is not None
                else status,
                "eligibility_status": status,
                "parameter": request.parameter,
                "location": point,
                "valid_at": at,
                "initialized_at": run if provenance else None,
                "prediction": interval,
                "model": public(candidate) if artifact else None,
                "baseline": baseline,
                "provenance": provenance,
                "limitations": [
                    "Regional backgrounds and station-level validation do not establish street-level accuracy.",
                    "Heat index remains a deterministic baseline when predicted humidity is unavailable.",
                ],
            }

        results = await asyncio.gather(*(one(point, key) for key, point in unique.items()))
        indexed = dict(zip(unique, results, strict=True))
        return [indexed[point.latitude, point.longitude] for point in points]
