"""Bounded synthetic PURA sensitivity and temporal-control experiments.

All routing inputs here are synthetic fixture data, not Delhi exposure evidence.
The experiment grid is frozen in ``CONFIG`` before each run.
"""

import csv
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import perf_counter
from uuid import UUID

from shapely.geometry import LineString

from app.services.risk.scoring import Weights
from app.services.routing import adaptation
from app.services.routing.engine import overlay
from app.services.routing.graph import WGS84, Traversal, build_graph
from app.services.routing.pura import Timeline, search, summarize

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "research"
SEED = 42
DEPARTURE = datetime(2026, 6, 1, 8, tzinfo=UTC)
SPEEDS_KMH = (3, 4, 5)
FORECAST_STEPS_SECONDS = (30, 60, 120)
DETOUR_PCT = (0, 10, 25, 50)
CONFIG = {
    "seed": SEED,
    "study_design": "one-factor-at-a-time deterministic synthetic fixture; no empirical inference",
    "graph": "5-edge directed graph with a 195.57 m shortest path and 295.60 m green alternative",
    "departure": DEPARTURE.isoformat(),
    "default_speed_m_s": 1.2,
    "detour_percent": list(DETOUR_PCT),
    "walking_speed_kmh": list(SPEEDS_KMH),
    "forecast_step_seconds": list(FORECAST_STEPS_SECONDS),
    "adaptation_min_improvement_percent": [2, 5, 10],
    "adaptation_max_extra_time_percent": [5, 15, 25],
    "environmental_time_series": "38C/1000Wm-2/100ug-m3 at departure, linearly declines to 20C/0Wm-2/5ug-m3 at +1 minute, then held constant",
    "objective_weights": {
        "time_dominant": {"time": 0.8, "heat": 0.1, "pollution": 0.1},
        "heat_dominant": {"time": 0.1, "heat": 0.8, "pollution": 0.1},
        "pollution_dominant": {"time": 0.1, "heat": 0.1, "pollution": 0.8},
        "balanced": {"time": 0.34, "heat": 0.33, "pollution": 0.33},
        "mixed_environmental": {"time": 0.2, "heat": 0.5, "pollution": 0.3},
    },
    "ehe_weights": {
        "baseline": {"thermal": 0.60, "solar": 0.25, "geography": 0.15},
        "thermal_emphasis": {"thermal": 0.80, "solar": 0.10, "geography": 0.10},
        "solar_emphasis": {"thermal": 0.25, "solar": 0.60, "geography": 0.15},
        "geography_emphasis": {"thermal": 0.45, "solar": 0.15, "geography": 0.40},
        "geography_excluded": {"thermal": 0.70, "solar": 0.30, "geography": 0},
        "solar_excluded": {"thermal": 0.80, "solar": 0, "geography": 0.20},
    },
}

POINTS = {
    1: (77.21, 28.63),
    2: (77.211, 28.63),
    3: (77.212, 28.63),
    4: (77.211, 28.631),
}


def make_graph():
    rows = []
    for edge_id, (u, v) in enumerate(((1, 2), (1, 2), (2, 3), (1, 4), (4, 3)), 1):
        line = LineString((POINTS[u], POINTS[v]))
        green = 1.0 if edge_id in (4, 5) else 0.0
        rows.append(
            {
                "id": UUID(int=edge_id),
                "from_osm": u,
                "to_osm": v,
                "edge_key": edge_id,
                "way_ids": [edge_id],
                "length_m": WGS84.geometry_length(line),
                "tags": {},
                "context": {"mapped_green_area_fraction": green, "covered_buffer_fraction": 1.0},
                "geometry": line.wkb,
            }
        )
    return build_graph(rows, "EPSG:32643")


def timeline(heat=(38, 20), solar=(1000, 0), pm25=(100, 5), *, hours=2):
    stamps = (DEPARTURE, DEPARTURE + timedelta(minutes=1), DEPARTURE + timedelta(hours=hours))
    return Timeline(
        stamps,
        tuple(
            {"temperature_2m": temp, "relative_humidity_2m": 50, "shortwave_radiation": rad}
            for temp, rad in zip(heat, solar, strict=True)
        )
        + (
            {
                "temperature_2m": heat[-1],
                "relative_humidity_2m": 50,
                "shortwave_radiation": solar[-1],
            },
        ),
        tuple({"pm2_5": val} for val in pm25) + ({"pm2_5": pm25[-1]},),
        "phase10-synthetic-frozen-v1",
    )


def route(
    graph,
    field,
    *,
    speed=1.2,
    weights=None,
    objective=None,
    budget=1000,
    departure=DEPARTURE,
    step=60,
):
    start = graph.edges[UUID(int=1)]
    finish = graph.edges[UUID(int=3)]
    extra = overlay(graph, (start, 0, POINTS[1], 0), (finish, 1, POINTS[3], 0))
    weights = weights or Weights()
    objective = objective or {"time": 0, "heat": 1, "pollution": 0}
    started = perf_counter()
    parts, meta = search(
        graph,
        extra,
        departure,
        speed,
        field,
        weights,
        objective,
        budget,
        datetime.now(UTC) + timedelta(seconds=5),
        step=step,
        max_labels=50,
        max_total=10000,
    )
    elapsed_ms = (perf_counter() - started) * 1000
    if parts is None:
        return {
            "status": "unavailable",
            "edge_ids": None,
            "distance_m": None,
            "duration_seconds": None,
            "heat_exposure": None,
            "pm25_exposure": None,
            "heat_coverage": "unavailable",
            "pm25_coverage": "unavailable",
            "limited": meta.get("limited", False),
            "runtime_ms": elapsed_ms,
            "expanded_labels": meta.get("expanded_labels"),
            "reason": meta.get("reason"),
        }
    summary = summarize(parts, departure, speed, field, weights)
    arrival = datetime.fromisoformat(summary["estimated_arrival_time"])
    return {
        "status": "available",
        "edge_ids": [part.edge.id.int for part in parts],
        "distance_m": sum(part.length for part in parts),
        "duration_seconds": (arrival - departure).total_seconds(),
        "heat_exposure": summary["experimental_heat_exposure_score_minutes"],
        "pm25_exposure": summary["modeled_pm25_exposure_ug_min_m3"],
        "heat_coverage": summary["environmental_coverage"]["heat"],
        "pm25_coverage": summary["environmental_coverage"]["pm25"],
        "limited": meta.get("limited", False),
        "runtime_ms": elapsed_ms,
        "expanded_labels": meta.get("expanded_labels"),
        "reason": None,
    }


def static_departure_timeline(dynamic):
    weather = dynamic.weather[0]
    pollution = dynamic.pollution[0]
    return Timeline(
        dynamic.times,
        (weather,) * len(dynamic.times),
        (pollution,) * len(dynamic.times),
        "departure-only",
    )


def decision_route(edge, duration, heat, pm):
    return {
        "traversals": [{"edge_id": edge, "start": 0, "end": 1}],
        "estimated_duration_seconds": duration,
        "experimental_heat_exposure_score_minutes": heat,
        "modeled_pm25_exposure_ug_min_m3": pm,
    }


def adaptation_sweep():
    weights = {"time": 0, "heat": 1, "pollution": 0}
    current = decision_route("a", 600, 100, 20)
    replacement = decision_route("b", 660, 100 * (1 - 0.08), 20)
    rows = []
    for threshold in (2, 5, 10):
        for time_limit in (5, 15, 25):
            result = adaptation.decision(
                current,
                replacement,
                weights,
                min_improvement_percent=threshold,
                max_extra_time_percent=time_limit,
            )
            rows.append(
                {"threshold_percent": threshold, "time_limit_percent": time_limit, **result}
            )
    checks = {
        "identical_route": adaptation.decision(
            current, {**replacement, "traversals": current["traversals"]}, weights
        )["status"],
        "missing_pollution": adaptation.decision(
            current, decision_route("c", 600, 70, None), {"time": 0, "heat": 0.5, "pollution": 0.5}
        )["status"],
        "excess_time": adaptation.decision(current, decision_route("d", 800, 0, 20), weights)[
            "status"
        ],
        "insignificant": adaptation.decision(
            current, decision_route("e", 600, 98, 20), weights, min_improvement_percent=5
        )["status"],
    }
    return rows, checks


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        return
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def run():
    graph = make_graph()
    base_timeline = timeline()
    shortest = route(
        graph,
        base_timeline,
        budget=1000,
        objective={"time": 1, "heat": 0, "pollution": 0},
    )
    detour_rows = []
    for percent in DETOUR_PCT:
        result = route(graph, base_timeline, budget=shortest["distance_m"] * (1 + percent / 100))
        detour_rows.append(
            {
                "detour_limit_percent": percent,
                "shortest_distance_m": shortest["distance_m"],
                **result,
            }
        )

    speed_rows = []
    for speed_kmh in SPEEDS_KMH:
        result = route(graph, base_timeline, speed=speed_kmh / 3.6)
        speed_rows.append({"speed_kmh": speed_kmh, **result})

    step_rows = []
    for step_seconds in FORECAST_STEPS_SECONDS:
        result = route(graph, base_timeline, step=step_seconds)
        step_rows.append({"step_seconds": step_seconds, **result})

    objective_rows = []
    for name, values in CONFIG["objective_weights"].items():
        obj = route(graph, base_timeline, objective=values)
        objective_rows.append({"objective": name, **values, **obj})

    ehes_rows = []
    for name, values in CONFIG["ehe_weights"].items():
        result = route(graph, base_timeline, weights=Weights(**values))
        ehes_rows.append({"component_weights": name, **values, **result})

    # Static departure-only selection and temporal traversal-time selection are
    # scored on the same frozen changing timeline for a fair paired evaluation.
    changing = timeline(heat=(38, 20), solar=(1000, 0), pm25=(100, 5))
    static_selected = route(
        graph,
        static_departure_timeline(changing),
        weights=Weights(),
        objective={"time": 0, "heat": 1, "pollution": 0},
    )
    temporal_selected = route(
        graph, changing, weights=Weights(), objective={"time": 0, "heat": 1, "pollution": 0}
    )

    def temporal_evaluate(edge_ids):
        parts = [Traversal(graph.edges[UUID(int=edge_id)]) for edge_id in edge_ids]
        summary = summarize(parts, DEPARTURE, 1.2, changing, Weights())
        return {
            "edge_ids": edge_ids,
            "distance_m": sum(part.length for part in parts),
            "duration_seconds": (
                datetime.fromisoformat(summary["estimated_arrival_time"]) - DEPARTURE
            ).total_seconds(),
            "heat_exposure": summary["experimental_heat_exposure_score_minutes"],
            "pm25_exposure": summary["modeled_pm25_exposure_ug_min_m3"],
            "coverage": summary["environmental_coverage"],
        }

    static_evaluated_temporally = temporal_evaluate(static_selected["edge_ids"] or [])
    temporal_evaluated_temporally = temporal_evaluate(temporal_selected["edge_ids"] or [])
    static_parts = static_selected["edge_ids"] or []
    temporal_control = {
        "scenario": "synthetic changing thermal conditions; static and temporal use same graph/departure",
        "static_departure_selected": static_selected,
        "temporal_pura_selected": temporal_selected,
        "temporal_evaluator_on_selected_paths": {
            "static_selected": static_evaluated_temporally,
            "temporal_selected": temporal_evaluated_temporally,
        },
        "inputs": {
            "times": [stamp.isoformat() for stamp in changing.times],
            "weather": changing.weather,
            "pm25": changing.pollution,
            "seed": SEED,
        },
        "static_route_edge_ids": static_parts,
        "same_route": static_selected["edge_ids"] == temporal_selected["edge_ids"],
    }

    # Other controls: constant conditions, second departure, forecast horizon,
    # and detour infeasibility.
    constant = Timeline(
        changing.times,
        (changing.weather[0],) * len(changing.times),
        (changing.pollution[0],) * len(changing.times),
        "constant",
    )
    warm_departure = route(
        graph, constant, weights=Weights(), objective={"time": 0, "heat": 1, "pollution": 0}
    )
    constant_static = route(
        graph,
        static_departure_timeline(constant),
        weights=Weights(),
        objective={"time": 0, "heat": 1, "pollution": 0},
    )
    cool_departure = route(
        graph,
        changing,
        weights=Weights(),
        objective={"time": 0, "heat": 1, "pollution": 0},
        departure=DEPARTURE + timedelta(hours=1),
    )
    horizon = Timeline(
        (DEPARTURE, DEPARTURE + timedelta(seconds=90)),
        (changing.weather[0], changing.weather[1]),
        (changing.pollution[0], changing.pollution[1]),
        "short-horizon",
    )
    horizon_case = route(
        graph, horizon, weights=Weights(), objective={"time": 0, "heat": 1, "pollution": 0}
    )
    constrained_case = route(graph, base_timeline, budget=shortest["distance_m"] * 1.1)

    adaptation_rows, adaptation_checks = adaptation_sweep()
    result = {
        "config": CONFIG,
        "synthetic_graph": {
            "route_options": {"short_route_edge_ids": [1, 3], "green_detour_edge_ids": [4, 5]},
            "shortest_distance_m": shortest["distance_m"],
        },
        "detour_sensitivity": detour_rows,
        "walking_speed_sensitivity": speed_rows,
        "forecast_step_sensitivity": step_rows,
        "objective_weight_sensitivity": objective_rows,
        "ehe_component_sensitivity": ehes_rows,
        "temporal_counterexample": temporal_control,
        "temporal_controls": {
            "constant_conditions": warm_departure,
            "constant_static_departure": constant_static,
            "cool_departure": cool_departure,
            "forecast_horizon_exhaustion": horizon_case,
            "detour_constrained": constrained_case,
        },
        "adaptation_sensitivity": adaptation_rows,
        "adaptation_control_status": adaptation_checks,
        "interpretation": "All sensitivity/temporal results are deterministic mechanism tests on synthetic inputs. They are not genuine environmental efficacy estimates. Runtime is local fixture timing.",
    }
    root = OUT / "experiments/sensitivity"
    root.mkdir(parents=True, exist_ok=True)
    (root / "phase10_sensitivity.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    for name, rows in (
        ("detour", detour_rows),
        ("walking_speed", speed_rows),
        ("forecast_step", step_rows),
        ("objective_weights", objective_rows),
        ("ehe_components", ehes_rows),
        ("adaptation", adaptation_rows),
    ):
        write_csv(OUT / "results/tables" / f"sensitivity_{name}.csv", rows)
    write_csv(
        OUT / "results/tables/synthetic_temporal_controls.csv",
        [
            {"case": "static_departure", **static_selected},
            {"case": "temporal_changing", **temporal_selected},
            {"case": "constant", **warm_departure},
            {"case": "cool_departure", **cool_departure},
            {"case": "forecast_horizon_exhaustion", **horizon_case},
            {"case": "detour_constrained", **constrained_case},
        ],
    )
    figures(result)
    print(
        json.dumps(
            {
                "output": str(root / "phase10_sensitivity.json"),
                "static_edges": static_selected["edge_ids"],
                "temporal_edges": temporal_selected["edge_ids"],
                "detour": [row["status"] for row in detour_rows],
            }
        )
    )


def figures(result):
    path = OUT / "results/figures"
    path.mkdir(parents=True, exist_ok=True)
    temporal = result["temporal_counterexample"]
    chosen = [temporal["static_departure_selected"], temporal["temporal_pura_selected"]]
    vals = [row["heat_exposure"] for row in chosen]
    detour = result["detour_sensitivity"]

    def svg(title, body, description):
        return f"""<svg xmlns="http://www.w3.org/2000/svg" width="900" height="520" viewBox="0 0 900 520" role="img" aria-labelledby="title desc"><title id="title">{title}</title><desc id="desc">{description}</desc><rect width="900" height="520" fill="white"/><text x="450" y="42" text-anchor="middle" font-family="Arial" font-size="23" font-weight="bold">{title}</text>{body}<text x="450" y="492" text-anchor="middle" font-family="Arial" font-size="14">Synthetic fixture inputs; mechanism evidence only, not field validation</text></svg>"""

    high = max(vals) if vals else 1
    body = '<line x1="120" y1="420" x2="800" y2="420" stroke="#333"/><line x1="120" y1="90" x2="120" y2="420" stroke="#333"/>'
    for i, (label, value, color) in enumerate(
        zip(("Static at departure", "Temporal PURA"), vals, ("#5875a4", "#3b8c6e"), strict=True)
    ):
        height = 285 * value / high
        x = 260 + i * 300
        body += f'<rect x="{x}" y="{420 - height:.1f}" width="130" height="{height:.1f}" fill="{color}"/><text x="{x + 65}" y="{410 - height:.1f}" text-anchor="middle" font-family="Arial" font-size="18">{value:.1f}</text><text x="{x + 65}" y="450" text-anchor="middle" font-family="Arial" font-size="15">{label}</text>'
    body += '<text x="35" y="245" transform="rotate(-90 35 245)" text-anchor="middle" font-family="Arial" font-size="16">EHES-min</text>'
    (path / "synthetic_temporal_counterexample.svg").write_text(
        svg(
            "Synthetic changing-heat route exposure",
            body,
            "Static departure-only and temporal PURA selected routes evaluated using synthetic time-varying conditions.",
        ),
        encoding="utf-8",
    )

    distances = [r["distance_m"] or 0 for r in detour]
    high = max(distances) or 1
    body = '<line x1="120" y1="420" x2="800" y2="420" stroke="#333"/><line x1="120" y1="90" x2="120" y2="420" stroke="#333"/>'
    pts = []
    for i, row in enumerate(detour):
        x = 170 + i * 190
        y = 420 - 285 * distances[i] / high
        pts.append(f"{x},{y:.1f}")
        body += f'<circle cx="{x}" cy="{y:.1f}" r="8" fill="#3b8c6e"/><text x="{x}" y="{y - 14:.1f}" text-anchor="middle" font-family="Arial" font-size="15">{distances[i]:.1f} m</text><text x="{x}" y="450" text-anchor="middle" font-family="Arial" font-size="14">{row["detour_limit_percent"]}%</text>'
    body += f'<polyline points="{" ".join(pts)}" fill="none" stroke="#3b8c6e" stroke-width="3"/><text x="460" y="475" text-anchor="middle" font-family="Arial" font-size="15">Maximum detour budget</text><text x="35" y="245" transform="rotate(-90 35 245)" text-anchor="middle" font-family="Arial" font-size="16">Selected distance (m)</text>'
    (path / "synthetic_detour_sensitivity.svg").write_text(
        svg(
            "Synthetic detour budget sensitivity",
            body,
            "Selected route distance at four detour budgets for one synthetic origin-destination pair.",
        ),
        encoding="utf-8",
    )

    def bar_figure(filename, title, labels, values, y_label, note):
        usable = [float(v) if v is not None else 0.0 for v in values]
        scale = max(usable, default=0) or 1
        width = 680 / max(1, len(usable))
        svg_body = '<line x1="125" y1="420" x2="810" y2="420" stroke="#333"/><line x1="125" y1="90" x2="125" y2="420" stroke="#333"/>'
        for i, (label, value) in enumerate(zip(labels, usable, strict=True)):
            x = 140 + i * width
            height = 270 * value / scale
            svg_body += f'<rect x="{x + 8:.1f}" y="{420 - height:.1f}" width="{max(width - 20, 14):.1f}" height="{height:.1f}" fill="#3b8c6e"/><text x="{x + width / 2:.1f}" y="{410 - height:.1f}" text-anchor="middle" font-family="Arial" font-size="13">{value:.1f}</text><text x="{x + width / 2:.1f}" y="440" text-anchor="middle" font-family="Arial" font-size="11">{label}</text>'
        svg_body += f'<text x="34" y="250" transform="rotate(-90 34 250)" text-anchor="middle" font-family="Arial" font-size="15">{y_label}</text><text x="450" y="475" text-anchor="middle" font-family="Arial" font-size="12">{note}</text>'
        (path / filename).write_text(svg(title, svg_body, note), encoding="utf-8")

    bar_figure(
        "sensitivity_walking_speed.svg",
        "Walking speed sensitivity on synthetic route",
        [f"{r['speed_kmh']} km/h" for r in result["walking_speed_sensitivity"]],
        [r["duration_seconds"] for r in result["walking_speed_sensitivity"]],
        "Duration (seconds)",
        "Synthetic route; one OD; no behavioral interpretation",
    )
    bar_figure(
        "sensitivity_forecast_step.svg",
        "Forecast time-step sensitivity on synthetic route",
        [f"{r['step_seconds']} s" for r in result["forecast_step_sensitivity"]],
        [r["heat_exposure"] for r in result["forecast_step_sensitivity"]],
        "EHES-min",
        "Synthetic timeline and one OD; step controls label time buckets",
    )
    bar_figure(
        "sensitivity_objective_heat.svg",
        "Objective-weight sensitivity: modeled heat exposure",
        [r["objective"] for r in result["objective_weight_sensitivity"]],
        [r["heat_exposure"] for r in result["objective_weight_sensitivity"]],
        "EHES-min",
        "Synthetic objective configurations; routes share frozen inputs",
    )
    bar_figure(
        "sensitivity_ehes_components.svg",
        "EHES component-weight sensitivity",
        [r["component_weights"] for r in result["ehe_component_sensitivity"]],
        [r["heat_exposure"] for r in result["ehe_component_sensitivity"]],
        "EHES-min",
        "Synthetic graph; experimental score, not validated thermal comfort",
    )
    bar_figure(
        "sensitivity_adaptation.svg",
        "Adaptation threshold sensitivity: replacement eligibility",
        [
            f"{r['threshold_percent']}% / {r['time_limit_percent']}%"
            for r in result["adaptation_sensitivity"]
        ],
        [1 if r["status"] == "replace" else 0 for r in result["adaptation_sensitivity"]],
        "Eligible (1=yes)",
        "Synthetic replacement with 8% score improvement and 10% time increase",
    )

    inventory = list(
        csv.DictReader((OUT / "results/tables/dataset_inventory.csv").open(encoding="utf-8"))
    )
    bar_figure(
        "geoai_dataset_counts.svg",
        "Retained GeoAI dataset sizes",
        [r["target"] for r in inventory],
        [int(r["rows"]) for r in inventory],
        "Aligned records (n)",
        "Observed targets joined to archived predictors; reused datasets",
    )

    geoai_path = OUT / "results/tables/geoai_exploratory_metrics.csv"
    if geoai_path.exists():
        geoai_rows = list(csv.DictReader(geoai_path.open(encoding="utf-8")))
        for target, unit in (
            ("pm25", "MAE (µg/m³)"),
            ("pm10", "MAE (µg/m³)"),
            ("air_temperature", "MAE (°C)"),
        ):
            subset = [r for r in geoai_rows if r["target"] == target]
            if subset:
                bar_figure(
                    f"geoai_{target}_mae.svg",
                    f"Exploratory {target} MAE by reused holdout",
                    [f"{r['split'].replace('_test', '')} {r['model']}" for r in subset],
                    [float(r["mae"]) for r in subset],
                    unit,
                    "Exploratory reused Phase 7B partitions; not independent validation",
                )

    ablation_path = OUT / "experiments/ablation/synthetic_route_choice.json"
    if ablation_path.exists():
        ablation = json.loads(ablation_path.read_text(encoding="utf-8"))
        bar_figure(
            "synthetic_geography_ablation.svg",
            "Synthetic geography ablation: modeled heat exposure",
            ["Geography included", "Geography excluded"],
            [
                ablation["full_objective"]["exposure"]["experimental_heat_exposure_score_minutes"],
                ablation["without_geography"]["exposure"][
                    "experimental_heat_exposure_score_minutes"
                ],
            ],
            "EHES-min",
            "Synthetic fixture; geography-heavy weights; PM exposure moves oppositely",
        )

    try:
        nav_rows = list(
            csv.DictReader(
                (OUT / "results/tables/navigation_performance.csv").open(encoding="utf-8")
            )
        )
        selected_names = {
            "route_constrained_matching_ms",
            "graph_wide_match_ms",
            "exposure_accounting_ms",
            "forecast_provider_series_miss_ms",
            "automatic_deviation_reroute_service_ms",
        }
        selected = [r for r in nav_rows if r["metric"] in selected_names]
        bar_figure(
            "navigation_performance.svg",
            "Phase 9 navigation component timings",
            [r["metric"].replace("_ms", "") for r in selected],
            [float(r["mean_ms"]) for r in selected],
            "Mean milliseconds",
            "Small local samples; counts retained in navigation_performance.csv",
        )
    except (OSError, KeyError, ValueError):
        pass

    scenarios_path = (
        ROOT / "data/raw/navigation-phase9-final-instrumented-20261126/scenario_metrics.csv"
    )
    if scenarios_path.exists():
        scenario_rows = list(csv.DictReader(scenarios_path.open(encoding="utf-8")))
        covered = [r for r in scenario_rows if r.get("heat_coverage_percent") not in (None, "")]
        if covered:
            bar_figure(
                "navigation_heat_coverage.svg",
                "Phase 9 simulated replay heat exposure coverage",
                [r["scenario"].replace("_", " ") for r in covered],
                [float(r["heat_coverage_percent"]) for r in covered],
                "Known heat coverage (%)",
                "Simulated GPS on genuine graph; missing cases omitted, not set to zero",
            )


if __name__ == "__main__":
    run()
