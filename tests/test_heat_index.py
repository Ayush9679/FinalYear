import pytest

from app.services.risk.heat_index import heat_index, to_celsius


def test_nws_reference_example_and_units():
    result = heat_index(to_celsius(96), 65)
    assert result["heat_index_c"] == pytest.approx(to_celsius(121), abs=0.5)
    assert result["calculation"] == "rothfusz"
    assert result["nws_category"] == "danger"
    assert to_celsius(32) == 0 and to_celsius(212) == 100


def test_preliminary_average_and_documented_adjustments():
    cool = heat_index(to_celsius(70), 50)
    assert cool["heat_index_c"] == pytest.approx(to_celsius(69.525))
    assert cool["applicability"] == "below_regression_threshold"
    assert heat_index(to_celsius(100), 10)["calculation"] == "rothfusz_low_humidity_adjustment"
    assert heat_index(to_celsius(85), 90)["calculation"] == "rothfusz_high_humidity_adjustment"
    assert (
        heat_index(to_celsius(85), 90)["heat_index_c"]
        > heat_index(to_celsius(85), 85)["heat_index_c"]
    )


@pytest.mark.parametrize("temperature,humidity", [(None, 50), (30, None)])
def test_missing(temperature, humidity):
    result = heat_index(temperature, humidity)
    assert result["heat_index_c"] is None and result["applicability"] == "missing_input"


@pytest.mark.parametrize(
    "temperature,humidity", [(30, 101), (30, -1), (float("nan"), 50), (30, float("inf"))]
)
def test_invalid(temperature, humidity):
    with pytest.raises(ValueError):
        heat_index(temperature, humidity)


@pytest.mark.parametrize("temperature,humidity", [(49, 80), (113, 20), (107, 80)])
def test_rejects_extrapolation(temperature, humidity):
    assert (
        heat_index(to_celsius(temperature), humidity)["applicability"]
        == "outside_operational_envelope"
    )
