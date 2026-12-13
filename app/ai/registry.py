import json
import re
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from app.ai.dataset import digest

ID = re.compile(r"[a-f0-9]{64}")
MAX_ARTIFACT = 8_000_000


def read_json(path: Path, limit: int = MAX_ARTIFACT):
    with path.open("rb") as file:
        raw = file.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Research artifact exceeds its size budget.")
    return json.loads(raw)


def write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(f".{uuid4().hex}.tmp")
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    temp.write_bytes(data)
    temp.replace(path)
    return sha256(data).hexdigest()


def save(root: Path, card: dict, predictions: list) -> str:
    identity = digest(
        [
            card["dataset_fingerprint"],
            card["configuration"],
            card["features"],
            card["gates"],
            card["model_version"],
            card["interval"],
            card["model"],
        ]
    )
    folder = root / identity
    if (folder / "card.json").is_file():
        return identity
    artifact = {"model": card["model"], "imputer_medians": card["imputer_medians"]}
    checksum = write_json(folder / "model.json", artifact)
    write_json(folder / "predictions.json", predictions)
    retained = card
    if card.get("model_version") == "geoai-fixed-lead-v1":
        split_hash = write_json(folder / "splits.json", card["split"])
        mask_hash = write_json(folder / "robustness-masks.json", card["robustness"]["masks"])
        retained = {key: value for key, value in card.items() if key != "split"} | {
            "robustness": {
                key: value for key, value in card["robustness"].items() if key != "masks"
            },
            "split_manifest_sha256": split_hash,
            "robustness_masks_sha256": mask_hash,
        }
    write_json(
        folder / "card.json",
        {key: value for key, value in retained.items() if key not in {"model", "imputer_medians"}}
        | {
            "id": identity,
            "status": "evaluated" if card["eligible_for_approval"] else "rejected",
            "trained_at": datetime.now(UTC).isoformat(),
            "artifact_sha256": checksum,
        },
    )
    return identity


def load(root: Path, identifier: str):
    if not ID.fullmatch(identifier):
        raise ValueError("Invalid model identifier.")
    directory = root / identifier
    if (
        directory.is_symlink()
        or (directory / "card.json").is_symlink()
        or (directory / "model.json").is_symlink()
    ):
        raise ValueError("Linked model artifacts are unsupported.")
    card = read_json(directory / "card.json")
    with (directory / "model.json").open("rb") as file:
        raw = file.read(MAX_ARTIFACT + 1)
    if (
        len(raw) > MAX_ARTIFACT
        or card["id"] != identifier
        or sha256(raw).hexdigest() != card["artifact_sha256"]
    ):
        raise ValueError("Model artifact integrity check failed.")
    return card, json.loads(raw)


def transition(root: Path, identifier: str, state: str):
    card, _ = load(root, identifier)
    if state == "approved" and (
        card["status"] != "evaluated"
        or not card["eligible_for_approval"]
        or card["approval_blockers"]
    ):
        raise ValueError("Model has not passed approval gates.")
    if state not in {"approved", "retired", "rejected"}:
        raise ValueError("Unsupported registry state.")
    write_json(root / identifier / "card.json", card | {"status": state})
    return identifier


def catalog(root: Path):
    if not root.is_dir():
        return []
    result = []
    from itertools import islice

    for path in islice(root.iterdir(), 100):
        if not ID.fullmatch(path.name):
            continue
        try:
            result.append(load(root, path.name)[0])
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted(result, key=lambda card: card["trained_at"], reverse=True)


def public(card):
    metadata = {
        key: card[key]
        for key in (
            "id",
            "target",
            "model_version",
            "chosen_model",
            "status",
            "trained_at",
            "artifact_sha256",
            "dataset_fingerprint",
            "features",
            "evaluation",
            "interval",
            "approval_blockers",
            "limitations",
        )
    }
    domain = card["domain"]
    return metadata | {
        **{
            key: card[key]
            for key in ("prediction_horizon_hours", "nominal_predictor_lead_hours")
            if key in card
        },
        "evaluation_domain": {
            "scope": domain["scope"],
            "locations": len(domain["evaluated_points"]),
            "months": domain["evaluated_months"],
            "valid_from": domain["valid_from"],
            "valid_to": domain["valid_to"],
        },
    }
