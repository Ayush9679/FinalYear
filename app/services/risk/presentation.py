from app.services.risk.background import value

POLLUTANTS = (
    "pm2_5",
    "pm10",
    "carbon_monoxide",
    "nitrogen_dioxide",
    "sulphur_dioxide",
    "ozone",
    "dust",
    "us_aqi",
    "european_aqi",
)


def background_properties(manifest: dict) -> dict:
    pollution = manifest["sources"]["air_quality"]
    weather = manifest["sources"]["weather"]
    derived = manifest["heat_index"]
    return {
        "air_temperature_c": derived["temperature_c"],
        "relative_humidity_percent": derived["relative_humidity_percent"],
        "heat_index_c": derived["heat_index_c"],
        "heat_index_category": derived["nws_category"],
        "shortwave_radiation_w_m2": value(weather, "shortwave_radiation"),
        "wind_speed_m_s": value(weather, "wind_speed_10m"),
        "pm25_ug_m3": value(pollution, "pm2_5"),
        "pm10_ug_m3": value(pollution, "pm10"),
        "us_aqi": value(pollution, "us_aqi"),
        "european_aqi": value(pollution, "european_aqi"),
        "heat_data_type": "DETERMINISTIC_DERIVED"
        if derived["heat_index_c"] is not None
        else "UNAVAILABLE",
        "weather_classification": weather.get("source", {}).get("classification"),
        "pollution_classification": pollution.get("source", {}).get("classification"),
        "pollution_source_resolution_m": pollution.get("source", {}).get("spatial_resolution_m"),
    }


def exposure_properties(manifest: dict, row: dict, *, include_background: bool = True) -> dict:
    details = row["details"]
    result = {
        "snapshot_id": manifest["id"],
        "dataset_id": manifest["dataset_id"],
        "algorithm_version": manifest["algorithm_version"],
        "requested_at": manifest["requested_at"],
        "experimental_heat_exposure_score": row["score"],
        "experimental_score_category": details["category"],
        "data_quality": details["quality"],
    } | {key: val for key, val in details.items() if key not in {"category", "quality"}}
    return result | (background_properties(manifest) if include_background else {})
