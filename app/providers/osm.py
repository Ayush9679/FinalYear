import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
from xml.etree import ElementTree as ET

import httpx

OVERPASS = {
    "main": "https://overpass-api.de/api/interpreter",
    "coffee": "https://overpass.private.coffee/api/interpreter",
    "asia": "https://ovp.dresel.systems/api-as/interpreter",
}
ATTRIBUTION = "© OpenStreetMap contributors (ODbL)"
MAX_BYTES = 12_000_000
MAX_ELEMENTS = 75_000
TAG_FILTERS = (
    ("building", None),
    ("leisure", "park|garden|recreation_ground"),
    ("natural", "wood|water|tree|grassland|scrub"),
    (
        "landuse",
        "forest|grass|recreation_ground|residential|commercial|industrial|meadow|village_green|reservoir",
    ),
    ("waterway", None),
    ("amenity", "drinking_water|shelter|bench"),
    ("public_transport", None),
    ("place", "square"),
)


@dataclass(frozen=True)
class OSMSource:
    data: bytes
    source: str
    acquired_at: datetime
    cache_hit: bool = False


def read_xml(data: bytes) -> ET.Element:
    if (
        len(data) > MAX_BYTES
        or b"\0" in data
        or b"<!doctype" in data.lower()
        or b"<!entity" in data.lower()
    ):
        raise ValueError("OSM payload exceeds the limit or includes unsupported XML declarations.")
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        raise ValueError("Invalid OSM XML.") from None
    if root.tag != "osm" or root.find("remark") is not None or len(root) > MAX_ELEMENTS:
        raise ValueError("OSM extract is incomplete or exceeds the element limit.")
    return root


def local_source(path: Path) -> OSMSource:
    with path.open("rb") as file:
        data = file.read(MAX_BYTES + 1)
    read_xml(data)
    return OSMSource(data, "local_osm_xml", datetime.fromtimestamp(path.stat().st_mtime, UTC))


def overpass_query(bounds: tuple[float, ...], timeout: int) -> str:
    west, south, east, north = bounds
    bbox = ",".join(f"{value:.7f}" for value in (south, west, north, east))
    filters = [
        f"way[highway]({bbox});",
        f"node[highway=bus_stop]({bbox});",
        f"node[barrier]({bbox});",
    ]
    filters.extend(
        f'nwr[{key}~"^({values})$"]({bbox});' if values else f"nwr[{key}]({bbox});"
        for key, values in TAG_FILTERS
    )
    return (
        f"[out:xml][timeout:{timeout}][maxsize:67108864];("
        + "".join(filters)
        + ");(._;>>;);out body;"
    )


def save_cache(destination: Path, data: bytes) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    pending = destination.with_suffix(f".{uuid4().hex}.tmp")
    pending.write_bytes(data)
    pending.replace(destination)


async def acquire(
    bounds: tuple[float, ...],
    cache: Path,
    *,
    endpoint: str,
    timeout_seconds: int,
    user_agent: str,
    request_budget: int,
    refresh: bool = False,
) -> OSMSource:
    if not 1 <= request_budget <= 2 or endpoint not in OVERPASS:
        raise ValueError("Invalid bounded Overpass configuration.")
    query = overpass_query(bounds, timeout_seconds)
    endpoints = [endpoint, *(name for name in OVERPASS if name != endpoint)][:request_budget]
    destinations = {
        instance: cache / (sha256(f"{instance}:{query}".encode()).hexdigest() + ".osm")
        for instance in endpoints
    }
    if not refresh:
        for instance, destination in destinations.items():
            if destination.is_file():
                cached = await asyncio.to_thread(local_source, destination)
                return OSMSource(cached.data, f"overpass_{instance}", cached.acquired_at, True)
    async with httpx.AsyncClient(
        follow_redirects=False, headers={"User-Agent": user_agent}
    ) as client:
        for instance in endpoints:
            try:
                async with (
                    asyncio.timeout(timeout_seconds + 8),
                    client.stream(
                        "GET",
                        OVERPASS[instance],
                        params={"data": query},
                        timeout=httpx.Timeout(timeout_seconds + 4, connect=8),
                    ) as response,
                ):
                    if response.status_code in {406, 429} or (
                        response.status_code == 503 and response.headers.get("Retry-After")
                    ):
                        # Stop the acquisition instead of starting a retry before the server's window.
                        raise ValueError(
                            "Overpass requested a cooldown. Retry later or use a cached extract."
                        )
                    if response.status_code != 200:
                        continue
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(data) + len(chunk) > MAX_BYTES:
                            raise ValueError("Overpass response exceeds the configured size limit.")
                        data.extend(chunk)
            except (TimeoutError, httpx.HTTPError):
                continue
            read_xml(bytes(data))
            destination = destinations[instance]
            await asyncio.to_thread(save_cache, destination, bytes(data))
            return OSMSource(bytes(data), f"overpass_{instance}", datetime.now(UTC))
    raise ValueError("Overpass is unavailable within the request budget.")
