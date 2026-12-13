# Geospatial study datasets

Phase 4 builds versioned pedestrian and mapped-context snapshots. The CLI acquires bounded OSM XML, OSMnx builds the walking graph and assembles features, NetworkX checks topology, GeoPandas supplies the feature frame, and Shapely and PyProj calculate context in metres. The API reads PostGIS using the existing async session and never contacts Overpass.

## Data and ingestion

The Connaught Place example covers approximately 1.76 km². Its study bounds are 77.2130° E, 28.6275° N, 77.2265° E, 28.6395° N. A 100 m projected buffer supplies additional context around the study boundary. The API coverage polygon is the original study area. OSM data completeness within that polygon remains unknown.

From the repository root in Windows PowerShell:

```powershell
$python = '.\venv\Scripts\python.exe'
& $python -m pip install -r requirements-dev.txt
& $python -m alembic upgrade head
& $python -m scripts.ingest_geospatial_data --slug connaught-place --name "Connaught Place, Delhi" --dry-run
$env:OSM_OVERPASS_INSTANCE = 'asia'
& $python -m scripts.ingest_geospatial_data --slug connaught-place --name "Connaught Place, Delhi" --request-budget 1 --output data/raw/geospatial-phase4 --persist --activate
& $python -m alembic check
```

Repeat the same ingest to reuse the cached extract and the existing dataset fingerprint. Choose an alternate supported Overpass instance by setting `OSM_OVERPASS_INSTANCE` to `coffee` or `asia` in the shell when needed. `--refresh` makes an intentional upstream request. For a genuine, already clipped local OSM XML extract, pass `--source local --osm-xml <file> --bbox WEST SOUTH EAST NORTH`. A GeoJSON Polygon file can replace the bounding box with `--polygon <file>`. If using a regional PBF in future, clip it and convert it to bounded OSM XML with an external tool such as Osmium before ingestion. Use the same directory for outputs only when intending to replace matching export files.

Other flags include `--max-area-km2`, `--buffer-m`, repeated `--radius`, `--timeout`, and `--request-budget`. Ingestion uses one request by default with an optional second allowlisted instance, a bounded timeout, a 12 MB XML cap, 75,000 top-level elements, 12,000 features, 30,000 eligible directed edges, and no concurrent upstream requests. Dry-run validates the area and acquisition budget without contacting OSM or writing to the database. The cache stores successful XML under ignored `data/raw/osm-cache/`. The CLI uses the existing protected development selector for all writes.

## Walking graph and spatial analysis

Walking candidates include ordinary streets, mapped footways, paths, pedestrian streets, and steps. Explicit foot restrictions, conditional access, forbidden road classes, and mapped restricted barriers are conservatively filtered. Pedestrian-specific one-way and forward/backward tags govern direction. Vehicle one-way tags alone leave walking bidirectional. Surface, lighting, sidewalks, steps, bridge, tunnel, layer, crossing, accessibility and other source tags are retained where present. The graph is directed and unsimplified. Each edge retains its source OSM way ID, orientation, and parallel key. Connections use shared source node IDs, so visually crossing lines do not create connections. Grade separation is limited by the topology encoded in OSM. No across-road connection is inferred by geometric proximity.

Features cover footprints, mapped greenery and trees, water, land use, major roads, pedestrian zones, rest facilities, and transport. An OSM object can bear multiple category labels but is stored once per dataset. OSMnx assembles geometry from node, way, and relation references and applies its geometry validity handling. The importer validates its result, flags any further repair, and counts rejected geometry. Missing height tags remain null. Height statistics use valid explicit heights in metres. Building levels remain source tags.

Storage and GeoJSON use EPSG:4326 with longitude first. Edge lengths use the WGS 84 ellipsoid. Local context uses a UTM zone selected from the study centre, with a local azimuthal equidistant projection at polar latitudes. Connaught Place uses UTM zone 43N, EPSG:32643. The analysis unions overlapping polygons within each category before computing coverage. Default radii are 25, 50, and 100 m. The observed footprint is intersected with the acquisition envelope. `covered_buffer_fraction` reports the fraction inside that envelope and `boundary_truncated` marks edge effects. Distance proxies describe the nearest mapped feature intersecting that radius or null when absent from the input. Land-use fractions are independent by category and may overlap.

Mapped trees, greenery, buildings, and roads are geographic proxies. They do not measure canopy, shade, concentration, temperature, or exposure. An unmapped tag or feature does not prove absence. A mapped facility's operating condition or public availability requires separate verification. A nearby mapped edge does not establish a physically accessible path to reach it.

## Database and provenance

Revision `0003_geospatial` adds the study area, versioned datasets, nodes, edges and mapped features. Dataset-specific composite foreign keys prevent dangling or cross-version edge endpoints. Edge context is stored once with the directed edge. The partial unique index permits one active dataset per study. A study-row lock makes activation transactional. A failed import preserves the prior active dataset. GiST indexes support boundary, node, edge, feature and edge-geography lookup, and GIN supports category filtering.

The snapshot fingerprint includes normalized graph and feature content, boundary, analysis settings, and software versions. Re-importing identical content reuses its dataset and stable IDs. Geographic export files include nodes, directed edges, features and a context CSV. The manifest records bounds, source, attribution, source time when reported, retrieval time, XML digest, CRS, graph statistics, missing tags and the algorithm version. Directed length includes each traversable direction. Keep the manifest with exports, cite the OSM contributors, and retain the ODbL notice. Roll back the migration only when the Phase 4 tables are empty or on a disposable branch.

## Verified Connaught Place sample

The Asia Overpass instance returned the bounded extract with OSM base timestamp `2026-11-24T21:21:23Z`. The verified active development snapshot contains 2,804 nodes, 6,236 enriched directed edges, 18 weak components, 18 strong components, and 1,108 mapped objects. The cached second import reused this fingerprint and inserted no second snapshot:

`4ccca2676cd67ea245fa7db780b1c63768abdb4824116730c7acf3e57c0b0075`

The local artifacts are under `data/raw/geospatial-phase4/<fingerprint>/`. There are 676 mapped buildings, 10 greenery features, 69 mapped trees, and zero matched water features in this extract. Only one building carries an explicit height tag, and 126 carry a building-level tag. These reflect source coverage at acquisition time. [Asia Overpass instance](https://ovp.dresel.systems/)

## Mobile HTTP API

All routes are GET under `/api/v1/geospatial` and accept guests. They read active dataset snapshots except for an explicitly addressed edge context, which remains available by versioned edge ID. The peer rate limit is 30 requests per minute. Coverage uses the study polygon and exposes the mapped or incomplete coverage state and a 90-day freshness indicator.

| Route | Parameters and response |
| --- | --- |
| `/study-areas` | Capped `limit` and optional slug `after`. Returns metadata and `next_cursor`. |
| `/study-areas/{study_area_id}` | Study slug. Returns active dataset metadata, boundary geometry, and statistics. |
| `/coverage` | `latitude`, `longitude`, optional `study_area_id`. Returns `covered` and the matching dataset. |
| `/network/nearest` | Coordinates, optional study slug, `radius_m`, and up to five candidates. Returns original and snapped coordinates, matching edge IDs, metric distances, and each candidate's closest endpoint node. |
| `/network/edges` | `west`, `south`, `east`, `north`, `study_area_id`, `limit` and UUID `cursor`. Returns a paginated GeoJSON FeatureCollection. |
| `/features` | Same viewport parameters, plus optional `category`. Returns a bounded GeoJSON FeatureCollection. |
| `/network/edges/{edge_id}/features` | Versioned edge UUID. Returns per-radius context; nulls preserve unavailable information. |

For example, `GET /api/v1/geospatial/network/nearest?latitude=28.6328&longitude=77.2197&study_area_id=connaught-place&radius_m=100`. Outside coverage or beyond all eligible edges the nearest API returns 404. The viewport limit defaults to 3 km², result limit to 100, and maximum snapping radius to 150 m. Features with many vertices have a labeled display simplification. Research exports preserve the stored geometry. Reset the cursor when the dataset version changes.

OpenStreetMap data is licensed under ODbL. Review attribution and share-alike requirements before distributing exports or derivative databases. Overpass is a public research acquisition service with fair-use limits. Bulk acquisition requires an appropriate extract or operated server. This module uses neither public Nominatim nor public tile servers. Destination autocomplete and basemap hosting remain separate decisions. [OSM copyright](https://www.openstreetmap.org/copyright), [Overpass manual](https://dev.overpass-api.de/overpass-doc/en/), [OSMnx reference](https://osmnx.readthedocs.io/en/stable/user-reference.html), [Geofabrik India](https://download.geofabrik.de/asia/india.html), [Nominatim policy](https://operations.osmfoundation.org/policies/nominatim/), [Tile policy](https://operations.osmfoundation.org/policies/tiles/)

## Verification and future research

```powershell
& $python -m pytest -q
$env:ECONAV_LIVE_DB_TESTS = '1'
$env:ECONAV_LIVE_ENV_TESTS = '1'
# Set the following only after activating the genuine Connaught Place dataset.
$env:ECONAV_LIVE_GEO_TESTS = '1'
& $python -m pytest -q
```

The PostGIS fixture tests roll back test rows. The real-data test reads the activated example and measures API latency including database connection overhead. Match Phase 3 readings to these versioned edges using disclosed provider-grid resolution, valid time, and forecast issuance. Keep environmental values distinct from geographic proxies and prevent future observations from leaking into prediction features. The stored directed topology and versioned edge features prepare inputs for future environmental weighting and PURA evaluation.
