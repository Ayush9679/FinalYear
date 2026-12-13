import json
from io import SEEK_CUR, SEEK_END, SEEK_SET, RawIOBase
from urllib.parse import urlsplit

import httpx
import numpy as np

from app.ai.spatial import ndvi
from app.providers.research_data import bounded_get

STAC = "https://earth-search.aws.element84.com/v1/search"
HOSTS = {"sentinel-cogs.s3.us-west-2.amazonaws.com", "sentinel-cogs.s3.amazonaws.com"}


class RangeRaster(RawIOBase):
    """Read a COG in small verified ranges through the shared Python TLS stack."""

    block_size = 128 * 1024
    max_blocks = 96

    def __init__(self, client: httpx.Client, url: str):
        super().__init__()
        self.client, self.url = client, url
        self.position = 0
        self.blocks = {}
        self.length = None
        self._block(0)

    def _block(self, index):
        if index in self.blocks:
            return self.blocks[index]
        if len(self.blocks) >= self.max_blocks:
            raise OSError("Satellite asset byte budget exhausted.")
        start = index * self.block_size
        stop = start + self.block_size - 1
        if self.length is not None:
            stop = min(stop, self.length - 1)
        with self.client.stream(
            "GET",
            self.url,
            headers={"Range": f"bytes={start}-{stop}", "Accept-Encoding": "identity"},
        ) as response:
            content_range = response.headers.get("Content-Range", "")
            try:
                prefix, size = content_range.split("/")
                total = int(size)
            except ValueError:
                raise OSError("Satellite source did not return a usable byte range.") from None
            stop = min(stop, total - 1)
            if (
                response.status_code != 206
                or prefix != f"bytes {start}-{stop}"
                or (self.length is not None and total != self.length)
            ):
                raise OSError("Satellite source returned an inconsistent byte range.")
            expected = stop - start + 1
            value = bytearray()
            for part in response.iter_raw(chunk_size=16384):
                if len(value) + len(part) > expected:
                    raise OSError("Satellite source exceeded the requested byte range.")
                value.extend(part)
            if len(value) != expected:
                raise OSError("Satellite source returned an incomplete byte range.")
        self.length = total
        self.blocks[index] = bytes(value)
        return self.blocks[index]

    def seek(self, offset, whence=SEEK_SET):
        origin = {SEEK_SET: 0, SEEK_CUR: self.position, SEEK_END: self.length}[whence]
        if origin + offset < 0:
            raise OSError("Invalid raster offset.")
        self.position = origin + offset
        return self.position

    def tell(self):
        return self.position

    def read(self, size=-1):
        remaining = max(0, self.length - self.position)
        size = remaining if size < 0 else min(size, remaining)
        if size > self.block_size * self.max_blocks:
            raise OSError("Satellite raster read exceeds the byte budget.")
        result = bytearray()
        while len(result) < size:
            block, offset = divmod(self.position, self.block_size)
            chunk = self._block(block)[offset : offset + size - len(result)]
            self.position += len(chunk)
            result.extend(chunk)
        return bytes(result)


async def scenes(bounds, start, end):
    w, s, e, n = bounds
    if not -180 <= w < e <= 180 or not -90 <= s < n <= 90 or max(e - w, n - s) > 0.04:
        raise ValueError("Satellite research window exceeds its geographic budget.")
    if not 0 <= (end - start).days <= 31:
        raise ValueError("Satellite search window must be at most 31 days.")
    async with httpx.AsyncClient() as client:
        content = await bounded_get(
            client,
            STAC,
            limit=1_000_000,
            params={
                "collections": "sentinel-2-l2a",
                "bbox": ",".join(map(str, bounds)),
                "datetime": f"{start}T00:00:00Z/{end}T23:59:59Z",
                "limit": 4,
            },
        )
    return json.loads(content)["features"]


def trusted_asset(scene, band):
    asset = scene["assets"][band]
    parsed = urlsplit(asset["href"])
    if (
        parsed.scheme != "https"
        or parsed.netloc not in HOSTS
        or parsed.query
        or parsed.fragment
        or not parsed.path.startswith("/sentinel-s2-l2a-cogs/")
        or not parsed.path.endswith(".tif")
    ):
        raise ValueError("Untrusted satellite asset.")
    return asset


def chip(scene, bounds):
    # Lazy optional research dependency. It is outside the API startup path.
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.warp import reproject, transform_bounds
    from rasterio.windows import Window, from_bounds

    assets = {band: trusted_asset(scene, band) for band in ("red", "nir", "scl")}
    with (
        rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"),
        httpx.Client(timeout=15, follow_redirects=False) as client,
    ):

        def open_band(band):
            url = assets[band]["href"]
            filename = f"{band}.tif"

            def open_range(path, mode="rb"):
                if path != filename or "r" not in mode:
                    raise FileNotFoundError(path)
                return RangeRaster(client, url)

            return rasterio.open(filename, opener=open_range)

        with open_band("red") as red_source:
            crs = red_source.crs
            window = from_bounds(
                *transform_bounds("EPSG:4326", crs, *bounds), transform=red_source.transform
            )
            window = (
                window.round_offsets()
                .round_lengths()
                .intersection(Window(0, 0, red_source.width, red_source.height))
            )
            if not 1 <= window.width * window.height <= 140000:
                raise ValueError("Satellite read exceeds the pixel budget.")
            red = red_source.read(1, window=window)
            transform = red_source.window_transform(window)

        def aligned(band):
            with open_band(band) as source:
                mapped = np.zeros(red.shape, dtype=np.uint16)
                src_bounds = rasterio.windows.bounds(
                    Window(0, 0, window.width, window.height), transform
                )
                src_window = from_bounds(
                    *transform_bounds(crs, source.crs, *src_bounds), transform=source.transform
                )
                src_window = (
                    src_window.round_offsets()
                    .round_lengths()
                    .intersection(Window(0, 0, source.width, source.height))
                )
                if not 1 <= src_window.width * src_window.height <= 150000:
                    raise ValueError("Auxiliary satellite read exceeds the pixel budget.")
                array = source.read(1, window=src_window)
                reproject(
                    array,
                    mapped,
                    src_transform=source.window_transform(src_window),
                    src_crs=source.crs,
                    dst_transform=transform,
                    dst_crs=crs,
                    resampling=Resampling.nearest,
                    src_nodata=0,
                    dst_nodata=0,
                )
                return mapped

        nir, scl = aligned("nir"), aligned("scl")
    a, b = (assets[band]["raster:bands"][0] for band in ("red", "nir"))
    result = ndvi(
        red,
        nir,
        scl,
        red_scale=a["scale"],
        red_offset=a["offset"],
        nir_scale=b["scale"],
        nir_offset=b["offset"],
    )
    available = np.isfinite(result)
    return {
        "scene_id": scene["id"],
        "acquired_at": scene["properties"]["datetime"],
        "published_at": scene["properties"].get("created"),
        "cloud_cover_pct": scene["properties"].get("eo:cloud_cover"),
        "bounds": list(bounds),
        "source": "Copernicus Sentinel-2 L2A via Element 84 Earth Search",
        "license": "Copernicus Sentinel Data legal notice",
        "assets": assets,
        "crs": str(crs),
        "native_red_nir_m": 10,
        "native_mask_m": 20,
        "processing_resolution_m": 10,
        "pixels": int(result.size),
        "valid_pixels": int(available.sum()),
        "mean_ndvi": float(np.nanmean(result)) if available.any() else None,
        "processing": "STAC reflectance scales and offsets; SCL 4/5/6/7; nearest class resampling",
    }
