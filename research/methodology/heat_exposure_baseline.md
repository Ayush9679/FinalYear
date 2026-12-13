# Heat exposure baseline experiment

Use the [heat-risk guide](../../docs/heat_risk.md) to generate one immutable snapshot at a known valid time. Record its graph and environmental fingerprints, CRS, weights, source times, and acquisition metadata with every experiment.

Compare the four configurations in `sensitivity.json` over the same physical geometric groups and missing-data mask. Evaluate distribution shifts and tied ranks separately. The availability mask is part of the result and must be reported. Edge-local differences come from the mapped greenery component. The environmental background is shared with its original provider resolution.

Keep future validation independent of the rule-based score. Forecast skill tests should use individually archived runs with known issuance and compare against suitable observations. For any decision made at a historical timestamp, enforce data availability at that timestamp and split temporal and spatial holdouts without leakage. Coarse CAMS and weather grids cannot establish street-level training targets.
