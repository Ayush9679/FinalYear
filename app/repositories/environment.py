from hashlib import sha256
from json import dumps

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.environment import EnvironmentalDataset
from app.schemas.environment import Series, StationReadings

SCHEMA_VERSION = 1
Dataset = Series | StationReadings


def dataset_identity(dataset: Dataset) -> tuple[str, dict]:
    payload = {"schema_version": SCHEMA_VERSION, "data": dataset.model_dump(mode="json")}
    identity = dataset.model_dump(mode="json", exclude={"source": {"retrieved_at"}, "found": True})
    encoded = dumps(
        {"schema_version": SCHEMA_VERSION, "data": identity},
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()
    return sha256(encoded).hexdigest(), payload


async def store_dataset(db: AsyncSession, dataset: Dataset) -> bool:
    times = (
        dataset.valid_times
        if isinstance(dataset, Series)
        else [reading.valid_at for reading in dataset.results]
    )
    if not times:
        return False
    fingerprint, payload = dataset_identity(dataset)
    source = dataset.source
    statement = (
        insert(EnvironmentalDataset)
        .values(
            fingerprint=fingerprint,
            provider=source.provider,
            product=source.product,
            classification=source.classification,
            first_valid_at=min(times),
            last_valid_at=max(times),
            initialized_at=source.initialized_at,
            retrieved_at=source.retrieved_at,
            payload=payload,
        )
        .on_conflict_do_nothing(index_elements=[EnvironmentalDataset.fingerprint])
        .returning(EnvironmentalDataset.fingerprint)
    )
    return await db.scalar(statement) is not None
