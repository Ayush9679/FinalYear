from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import geopandas as gpd
import httpx
import pandas as pd
import pytest
from shapely.geometry import GeometryCollection, LineString, Point, Polygon, box

from app.providers import osm
from app.providers.osm import OSMSource, overpass_query, read_xml
from app.services.geospatial import (
    acquisition_boundary,
    bounds_polygon,
    build,
    enrich,
    extract_geometries,
    feature_categories,
    metrics_crs,
    study_boundary,
)

BBOX = (77.213, 28.6275, 77.2265, 28.6395)
PREFIX = "/api/v1/geospatial"
FIXTURE = b"""<osm version="0.6">
  <node id="1" lon="77.216" lat="28.633"/>
  <node id="2" lon="77.218" lat="28.633"/>
  <node id="3" lon="77.217" lat="28.632"/>
  <node id="4" lon="77.217" lat="28.634"/>
  <node id="5" lon="77.215" lat="28.633"/>
  <node id="6" lon="77.2161" lat="28.6331"><tag k="natural" v="tree"/></node>
  <node id="7" lon="77.2158" lat="28.6331"/>
  <node id="8" lon="77.2168" lat="28.6331"/>
  <node id="9" lon="77.2168" lat="28.6334"/>
  <node id="10" lon="77.2158" lat="28.6334"/>
  <way id="100"><nd ref="1"/><nd ref="2"/><tag k="highway" v="footway"/><tag k="oneway:foot" v="yes"/></way>
  <way id="101"><nd ref="1"/><nd ref="2"/><tag k="highway" v="steps"/><tag k="surface" v="stone"/></way>
  <way id="102"><nd ref="3"/><nd ref="4"/><tag k="highway" v="footway"/><tag k="bridge" v="yes"/><tag k="layer" v="1"/></way>
  <way id="103"><nd ref="5"/><nd ref="1"/><tag k="highway" v="service"/><tag k="access" v="private"/></way>
  <way id="104"><nd ref="7"/><nd ref="8"/><nd ref="9"/><nd ref="10"/><nd ref="7"/><tag k="building" v="yes"/><tag k="height" v="8 m"/><tag k="leisure" v="garden"/></way>
</osm>"""


@pytest.fixture
def geo_snapshot():
    boundary, area = study_boundary(bounds_polygon(BBOX), 3)
    return build(
        OSMSource(FIXTURE, "synthetic_test", datetime(2025, 1, 1, tzinfo=UTC)),
        "geo-test",
        "Test study",
        boundary,
        area,
        acquisition_boundary(boundary, 100),
        (25, 50),
        100,
    )


def test_graph_topology_access_and_provenance(geo_snapshot):
    manifest = geo_snapshot.manifest
    assert manifest["stats"]["weak_components"] == 2
    assert manifest["stats"]["node_count"] == 4
    assert manifest["stats"]["edge_count"] == 5
    assert manifest["settings"]["metric_crs"] == "EPSG:32643"
    pairs = [(e["from_osm"], e["to_osm"], e["way_ids"][0]) for e in geo_snapshot.edges]
    assert (1, 2, 100) in pairs and (2, 1, 100) not in pairs
    assert (1, 2, 101) in pairs and (2, 1, 101) in pairs
    assert all(way != 103 for _, _, way in pairs)
    assert any(e["tags"].get("bridge") == "yes" for e in geo_snapshot.edges)
    assert all(180 < e["length_m"] < 240 for e in geo_snapshot.edges)
    assert len({(e["from_osm"], e["to_osm"], e["edge_key"]) for e in geo_snapshot.edges}) == len(
        pairs
    )
    assert manifest["stats"]["feature_categories"]["building"] == 1
    assert manifest["stats"]["feature_categories"]["greenery"] == 1
    assert manifest["stats"]["feature_categories"]["tree"] == 1
    assert all(len(item["context"]) == 2 for item in geo_snapshot.edges)


@pytest.mark.parametrize(
    "bounds", [(77, 29, 76, 30), (float("nan"), 1, 2, 3), (0, 0, 1, float("inf")), (0, -91, 1, 3)]
)
def test_rejects_invalid_bounds(bounds):
    with pytest.raises(ValueError, match="bounds"):
        bounds_polygon(bounds)


def test_projected_area_and_source_limits():
    boundary, area = study_boundary(bounds_polygon(BBOX), 3)
    assert 1.7 < area < 1.9
    assert metrics_crs(151.2, -33.8).to_epsg() == 32756
    assert acquisition_boundary(boundary, 100).area > boundary.area
    with pytest.raises(ValueError):
        study_boundary(box(75, 28, 78, 29), 3)
    with pytest.raises(ValueError):
        study_boundary(Polygon([(0, 0), (1, 1), (0, 1), (1, 0), (0, 0)]), 3)
    with pytest.raises(ValueError):
        read_xml(b"<!DOCTYPE osm><osm/>")
    with pytest.raises(ValueError):
        read_xml(b"<osm><remark>timeout</remark></osm>")
    query = overpass_query(BBOX, 25)
    assert "[timeout:25]" in query and "(28.6275000,77.2130000,28.6395000,77.2265000)" in query


def test_proxy_features_union_missing_and_boundary():
    boundary = box(77.216, 28.632, 77.218, 28.634)
    e = [{"geometry": LineString([(77.216, 28.633), (77.218, 28.633)])}]
    building = {
        "geometry": box(77.2161, 28.6329, 77.2164, 28.6332),
        "tags": {},
        "categories": ["building"],
    }
    park = {
        "geometry": building["geometry"],
        "tags": {"leisure": "park"},
        "categories": ["greenery"],
    }
    water = {"geometry": Point(77.217, 28.633), "tags": {}, "categories": ["water"]}
    enrich(e, [building, building, park, water], boundary, boundary, (50,))
    values = e[0]["context"]["50"]
    assert values["mapped_building_area_fraction"] == pytest.approx(
        values["mapped_green_area_fraction"]
    )
    assert 0 < values["mapped_building_area_fraction"] < 1
    assert values["mapped_building_height_mean_m"] is None
    assert values["distance_to_mapped_water_m"] == pytest.approx(0, abs=0.01)
    assert values["distance_to_mapped_rest_facility_m"] is None
    assert values["boundary_truncated"] and values["source_completeness"] == "unknown"
    assert feature_categories({"natural": "water"}, building["geometry"]) == ["water"]
    assert feature_categories({"landuse": "residential"}, building["geometry"]) == ["land_use"]
    assert feature_categories({"building": "yes"}, GeometryCollection()) == []


async def test_geospatial_http_input_and_openapi(app, client_for):
    async with client_for(app) as client:
        assert (
            await client.get(PREFIX + "/coverage", params={"latitude": "nan", "longitude": 77})
        ).status_code == 422
        assert (
            await client.get(
                PREFIX + "/network/nearest",
                params={"latitude": 28, "longitude": 77, "radius_m": 151},
            )
        ).json()["error"]["code"] == "SNAP_RADIUS_LIMIT"
        for _ in range(28):
            response = await client.get(
                PREFIX + "/features",
                params={
                    "west": 76,
                    "east": 78,
                    "south": 28,
                    "north": 29,
                    "study_area_id": "area",
                },
            )
            assert response.status_code == 422
        assert (await client.get(PREFIX + "/study-areas")).status_code == 429
        schema = (await client.get("/openapi.json")).json()
        assert PREFIX + "/features" in schema["paths"]
        assert "security" not in schema["paths"][PREFIX + "/coverage"]["get"]


def test_feature_geometry_repair_and_category_deduplication():
    crossed = Polygon([(77.21, 28.63), (77.22, 28.64), (77.21, 28.64), (77.22, 28.63)])
    index = pd.MultiIndex.from_tuples([("way", 1), ("way", 2)])
    frame = gpd.GeoDataFrame(
        geometry=[crossed, GeometryCollection([Point(77.21, 28.63)])], index=index, crs=4326
    )
    rows, skipped = extract_geometries(
        frame,
        {("way", 1): {"building": "yes", "leisure": "garden"}},
        box(77.20, 28.60, 77.23, 28.65),
    )
    (row,) = rows
    assert row["geometry"].is_valid and row["geometry"].geom_type == "MultiPolygon"
    assert row["categories"] == ["building", "greenery"]
    assert row["quality_flags"][0].startswith("repaired:")
    assert skipped == {"unsupported_geometry": 1}


async def test_bounded_provider_identification_and_cache(monkeypatch):
    real_client = httpx.AsyncClient
    requests = []

    def upstream(request):
        requests.append(request)
        assert request.url.host == "ovp.dresel.systems"
        assert request.headers["User-Agent"] == "EcoNav-AI research test"
        assert "way[highway]" in request.url.params["data"]
        return httpx.Response(200, content=FIXTURE)

    monkeypatch.setattr(
        osm.httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(upstream), **kwargs),
    )
    params = {
        "endpoint": "asia",
        "timeout_seconds": 10,
        "user_agent": "EcoNav-AI research test",
        "request_budget": 1,
    }
    with TemporaryDirectory(prefix="econav-geo-cache-") as folder:
        tmp_path = Path(folder)
        fetched = await osm.acquire(BBOX, tmp_path, **params)
        cached = await osm.acquire(BBOX, tmp_path, **params)
        assert not fetched.cache_hit and cached.cache_hit
        assert cached.data == fetched.data and len(requests) == 1
        with pytest.raises(ValueError):
            await osm.acquire(BBOX, tmp_path, **(params | {"endpoint": "https://example.invalid"}))
