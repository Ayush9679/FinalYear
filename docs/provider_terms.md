# Data provider terms review

Reviewed 26 November 2026. Terms can change; recheck immediately before launch.

- **Open-Meteo hosted Free API:** the current provider terms restrict the free
  API to non-commercial use and specify daily/hourly/minute request ceilings,
  CC BY 4.0 data licensing, and no availability/accuracy warranty. A commercial
  EcoNav offering needs an appropriate subscription or another provider. This
  repository makes no paid API purchase. [Official terms](https://open-meteo.com/en/terms)
- **OpenAQ:** current terms require account/API key for programmatic platform
  use, require OpenAQ and source attribution, and make source-specific licenses
  the consumer's responsibility. The API exposes a licenses resource; inspect
  the selected source's `sourceUrl` and permissions before reuse or
  redistribution. Higher documented rate limits require a separate agreement.
  OpenAQ remains disabled by default. [Terms](https://docs.openaq.org/about/terms),
  [license resource](https://docs.openaq.org/resources/licenses),
  [API-key setup](https://docs.openaq.org/using-the-api/api-key)
- **OpenStreetMap:** OSM data carries ODbL obligations and attribution. The
  application responses include attribution and a license link; mobile maps
  must show attribution where map data is rendered. The public raster tile
  service is best-effort and has strict identification, caching, attribution,
  and no-prefetch requirements; do not use it for offline/bulk downloads.
  [OSM copyright](https://www.openstreetmap.org/copyright),
  [tile policy](https://operations.osmfoundation.org/policies/tiles/)
- **Satellite/research datasets:** Landsat, Sentinel-2, OpenAQ archives, NOAA,
  and derived research files retain provider/source-specific provenance. The
  repository correctly records unresolved source-level license metadata for
  some imported OpenAQ rows. Do not redistribute a research artifact until
  the exact source and applicable terms have been checked.

This is an operational inventory, not legal advice. Commercial launch approval
remains unresolved for free Open-Meteo access and any individual third-party
dataset with unknown terms.
