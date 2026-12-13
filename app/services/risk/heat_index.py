from math import isfinite, sqrt

METHOD_VERSION = "noaa-wpc-heat-index-v1"
ASSUMPTIONS = "Shaded conditions and light wind. The result is a derived apparent temperature."


def to_celsius(fahrenheit: float) -> float:
    return (fahrenheit - 32) * 5 / 9


def heat_index(temperature_c: float | None, humidity: float | None) -> dict:
    result = {
        "temperature_c": temperature_c,
        "relative_humidity_percent": humidity,
        "heat_index_c": None,
        "methodology": METHOD_VERSION,
        "calculation": None,
        "applicability": "missing_input",
        "assumptions": ASSUMPTIONS,
        "nws_category": None,
    }
    if (temperature_c is not None and not isfinite(temperature_c)) or (
        humidity is not None and (not isfinite(humidity) or not 0 <= humidity <= 100)
    ):
        raise ValueError("Heat index requires finite temperature and humidity from 0 to 100%.")
    if temperature_c is None or humidity is None:
        return result
    t, rh = temperature_c * 9 / 5 + 32, humidity
    # EcoNav's conservative operational envelope. NOAA warns against extreme extrapolation.
    if not 50 <= t <= 112:
        return result | {"applicability": "outside_operational_envelope"}
    preliminary = (0.5 * (t + 61 + (t - 68) * 1.2 + rh * 0.094) + t) / 2
    if preliminary < 80:
        return result | {
            "heat_index_c": to_celsius(preliminary),
            "calculation": "preliminary",
            "applicability": "below_regression_threshold",
        }
    if t < 80 or (t > 100 and rh > 60):
        return result | {"applicability": "outside_operational_envelope"}
    hi = (
        -42.379
        + 2.04901523 * t
        + 10.14333127 * rh
        - 0.22475541 * t * rh
        - 0.00683783 * t**2
        - 0.05481717 * rh**2
        + 0.00122874 * t**2 * rh
        + 0.00085282 * t * rh**2
        - 0.00000199 * t**2 * rh**2
    )
    method = "rothfusz"
    if rh < 13 and 80 <= t <= 112:
        hi -= ((13 - rh) / 4) * sqrt(max(0, (17 - abs(t - 95)) / 17))
        method = "rothfusz_low_humidity_adjustment"
    elif rh > 85 and 80 <= t <= 87:
        hi += ((rh - 85) / 10) * ((87 - t) / 5)
        method = "rothfusz_high_humidity_adjustment"
    if hi > 130:
        return result | {"applicability": "outside_operational_envelope"}
    category = (
        "extreme_danger"
        if hi >= 125
        else "danger"
        if hi >= 103
        else "extreme_caution"
        if hi >= 90
        else "caution"
        if hi >= 80
        else None
    )
    return result | {
        "heat_index_c": to_celsius(hi),
        "calculation": method,
        "applicability": "applicable",
        "nws_category": category,
    }
