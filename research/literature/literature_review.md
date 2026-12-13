# Focused literature review and novelty assessment

Search completed 26 November 2026 using DOI/publisher pages, PubMed, institutional repositories, primary society pages and paper repositories. This is a targeted narrative review, not a systematic review: queries centered on heat-aware pedestrian route choice, pollution exposure routing, time-dependent routing, GeoAI spatial validation and predictive uncertainty. Twenty-five sources with verifiable DOI or stable publisher/primary links are in `comparison_matrix.csv`; BibTeX is in `references.bib`. Some publisher full texts were paywalled; summaries therefore rely on abstracts and authoritative metadata where noted.

## Evidence themes

### Thermal exposure and pedestrian choice

Observed route-choice evidence supports a behavioral response to heat and solar exposure. Melnikov et al. study thermal regulation in hot urban walking; Basu et al. use Boston trips and UTCI to estimate heat-sensitive perceived distance and accessibility; a Tokyo participant experiment reports preference for shaded streets. These studies establish the relevance of heat in route choice, while highlighting that modeled or remote-sensed thermal proxies should not be mistaken for individual pedestrian comfort. Recent route-planning studies use modeled PET/UTCI or solar exposure and report case-specific potential reductions, but those modeled results do not independently validate EcoNav’s Delhi exposure estimates.

### Pollution-aware route planning

Pollution route planning predates EcoNav. Network exposure estimation, web-based cyclist guidance, mobile low-cost sensor mapping, and comparisons of shortest versus lower-exposure routes are established. Wu et al. explicitly use spatial cross-validation and report route trade-offs in Taipei, Osaka and Seoul. Consequently, a pollution objective over a pedestrian graph is an application integration, not a novel algorithm by itself. Key differences in study mode, city, sensor quality, spatial resolution and exposure dose mean headline reductions cannot be transferred to EcoNav.

### Temporal routing and multiple objectives

Time-dependent shortest-path and multi-criteria shortest-path methods are mature fields. PURA’s time discretization, no-wait search and multi-label approximation should be presented as a bounded implementation choice. Its approximation and label caps preclude a claim of global continuous-time Pareto optimality. The relevant empirical question is whether forecast variation changes route choices and measured exposure; the retained Phase 8 benchmark found no changes in its tested cases.

### GeoAI, spatial validation and uncertainty

Spatial and temporal dependence can make random train/test splits optimistic. Structured cross-validation and spatial blocking are well-established recommendations. Distribution-free conformal inference gives marginal coverage under exchangeability assumptions; time dependence and geographic shift complicate those guarantees. EcoNav’s rejected model cards and Phase 10 diagnostics do not support calibrated uncertainty-aware routing. Fixed-lead forecast availability, sparse station coverage, extreme positive model bias on pollutant targets, and reused partitions are material restrictions.

## Novelty assessment

No first-of-kind or new shortest-path algorithm claim is justified. Related work already combines modeled thermal risk or pollution exposure with route choice, and temporal routing is foundational. The defensible contribution is a reproducible engineering and methodological integration: frozen environmental timelines; explicit missing-data eligibility; temporal exposure integration; conservative refusal to extrapolate unavailable values; exposure bookkeeping across route revisions; adaptive rerouting; and replay verification on a genuine street graph using explicitly simulated GPS. The empirical contribution is currently negative/inconclusive: a small retained paired benchmark found identical static and temporal paths, and independent street-level environmental benefit was not measured.

Recommended research title: **Forecast-Aware Multi-Objective Pedestrian Routing with Exposure Accounting: A Reproducible Engineering Evaluation in a Data-Sparse Urban Context**. Retain PURA as the implemented system designation. Use “uncertainty-aware” or “hyperlocal predictive” in a research title only after independently calibrated uncertainty and street-scale validation exist.

## Selected verified literature

The matrix records each source’s method, data needs, finding, limitation and EcoNav relevance. Foundational context includes LCZ, UTCI, time-dependent shortest paths, and structured spatial/temporal validation; application evidence includes pedestrian heat choice and pollution-aware active travel. DOI links are canonical citation locators; a link does not imply full-text access.
