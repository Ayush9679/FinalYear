from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.geospatial import geometry


class RiskSnapshot(Base):
    __tablename__ = "risk_snapshots"
    __table_args__ = (
        UniqueConstraint("id", "dataset_id"),
        CheckConstraint("mode IN ('current','forecast','historical')", name="mode"),
        CheckConstraint("grid_size_m IN (50,100,250)", name="grid_size"),
        Index("ix_risk_snapshot_dataset_time", "dataset_id", "requested_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("geospatial_datasets.id"))
    mode: Mapped[str] = mapped_column(String(12))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    grid_size_m: Mapped[int]
    manifest: Mapped[dict] = mapped_column(JSONB)


class RoadExposure(Base):
    __tablename__ = "road_edge_exposures"
    __table_args__ = (
        ForeignKeyConstraint(
            ["snapshot_id", "dataset_id"],
            ["risk_snapshots.id", "risk_snapshots.dataset_id"],
            name="fk_risk_edge_snapshot_version",
        ),
        ForeignKeyConstraint(
            ["edge_id", "dataset_id"],
            ["pedestrian_edges.id", "pedestrian_edges.dataset_id"],
            name="fk_risk_edge_geo_version",
        ),
        CheckConstraint("score BETWEEN 0 AND 100", name="score_range"),
        Index("ix_risk_road_edge", "edge_id"),
    )

    snapshot_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    edge_id: Mapped[UUID] = mapped_column(primary_key=True)
    dataset_id: Mapped[str] = mapped_column(String(64))
    score: Mapped[float | None]
    details: Mapped[dict] = mapped_column(JSONB)


class RiskGridCell(Base):
    __tablename__ = "risk_grid_cells"
    __table_args__ = (
        CheckConstraint("score BETWEEN 0 AND 100", name="score_range"),
        CheckConstraint("area_m2 > 0 AND area_m2 < 'Infinity'::double precision", name="area"),
        CheckConstraint("ST_IsValid(geom) AND NOT ST_IsEmpty(geom)", name="valid_geometry"),
        Index("ix_risk_grid_geom", "geom", postgresql_using="gist"),
    )

    snapshot_id: Mapped[str] = mapped_column(ForeignKey("risk_snapshots.id"), primary_key=True)
    cell_id: Mapped[str] = mapped_column(String(30), primary_key=True)
    geom: Mapped[object] = mapped_column(geometry("MULTIPOLYGON"))
    area_m2: Mapped[float]
    score: Mapped[float | None]
    details: Mapped[dict] = mapped_column(JSONB)
