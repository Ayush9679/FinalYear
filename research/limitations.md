# Phase 10 limitations

- Archived fixed-lead forecast data do not provide independently verified publication timestamps; assumed lead cutoffs cannot prove online availability.
- OpenAQ station records and NOAA GHCNh observations are sparse point observations and do not validate street-scale environmental fields. Source-provider metadata and license terms vary; OpenAQ rows can have unspecified underlying provider/license.
- The phase7b pollution and temperature evaluations use reused holdouts for exploratory refinement; no new untouched final evaluation was created.
- No new prediction interval calibration or independent coverage evaluation was performed. Rejected registry cards and their gates remain authoritative.
- Phase 8 route comparisons are small, historical and yielded identical paths. Zero differences and degenerate bootstrap intervals do not establish equivalence or benefit.
- Synthetic detour, speed, objective, EHES, adaptation, time-step and temporal experiments were completed as mechanism tests only; genuine OD sensitivity over frozen forecasts remains unavailable.
- Phase 9 GPS observations were simulated on a genuine graph; there is no mobile-device field accuracy evidence.
- Runtime values have low sample counts and are local, not production-scale service-level evidence.
- Sentinel-2, OSM and meteorological products retain their respective provider licenses, spatial resolutions and temporal support; they are not independent street-level pedestrian exposure measurements.
- Figures are vector SVG; no raster converter is installed, so PNG output was unavailable.
