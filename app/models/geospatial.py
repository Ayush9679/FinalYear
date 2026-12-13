from uuid import UUID

from geoalchemy2 import Geometry
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def geometry(kind):
    return Geometry(kind, srid=4326, spatial_index=False)


class StudyArea(Base):
    __tablename__ = "geospatial_study_areas"
    slug: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))


class GeoDataset(Base):
    __tablename__ = "geospatial_datasets"
    __table_args__ = (
        Index("ix_geo_dataset_boundary", "boundary", postgresql_using="gist"),
        Index("uq_geo_dataset_active", "study_slug", unique=True, postgresql_where=text("active")),
        CheckConstraint("ST_IsValid(boundary) AND NOT ST_IsEmpty(boundary)", name="valid_boundary"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    study_slug: Mapped[str] = mapped_column(ForeignKey("geospatial_study_areas.slug"), index=True)
    boundary: Mapped[object] = mapped_column(geometry("POLYGON"))
    active: Mapped[bool] = mapped_column(default=False)
    manifest: Mapped[dict] = mapped_column(JSONB)


class PedestrianNode(Base):
    __tablename__ = "pedestrian_nodes"
    __table_args__ = (Index("ix_pedestrian_nodes_geom", "geom", postgresql_using="gist"),)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("geospatial_datasets.id"), primary_key=True)
    osm_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    geom: Mapped[object] = mapped_column(geometry("POINT"))
    tags: Mapped[dict] = mapped_column(JSONB)


class PedestrianEdge(Base):
    __tablename__ = "pedestrian_edges"
    __table_args__ = (
        ForeignKeyConstraint(
            ["dataset_id", "from_osm"],
            ["pedestrian_nodes.dataset_id", "pedestrian_nodes.osm_id"],
            name="fk_edge_from_node",
        ),
        ForeignKeyConstraint(
            ["dataset_id", "to_osm"],
            ["pedestrian_nodes.dataset_id", "pedestrian_nodes.osm_id"],
            name="fk_edge_to_node",
        ),
        UniqueConstraint("dataset_id", "from_osm", "to_osm", "edge_key"),
        UniqueConstraint("id", "dataset_id", name="uq_pedestrian_edge_id_dataset"),
        CheckConstraint(
            "length_m > 0 AND length_m < 'Infinity'::double precision", name="metric_length"
        ),
        CheckConstraint("ST_IsValid(geom) AND NOT ST_IsEmpty(geom)", name="valid_geometry"),
        Index("ix_pedestrian_edges_geom", "geom", postgresql_using="gist"),
        Index("ix_pedestrian_edges_geography", text("(geom::geography)"), postgresql_using="gist"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    dataset_id: Mapped[str] = mapped_column(String(64), index=True)
    from_osm: Mapped[int] = mapped_column(BigInteger)
    to_osm: Mapped[int] = mapped_column(BigInteger)
    edge_key: Mapped[int]
    way_ids: Mapped[list] = mapped_column(JSONB)
    geom: Mapped[object] = mapped_column(geometry("LINESTRING"))
    length_m: Mapped[float]
    tags: Mapped[dict] = mapped_column(JSONB)
    context: Mapped[dict] = mapped_column(JSONB)


class GeoObject(Base):
    __tablename__ = "geospatial_features"
    __table_args__ = (
        CheckConstraint("object_type IN ('node','way','relation')", name="osm_type"),
        CheckConstraint(
            "ST_IsValid(geom) AND NOT ST_IsEmpty(geom) AND GeometryType(geom) IN ('POINT','LINESTRING','MULTILINESTRING','POLYGON','MULTIPOLYGON')",
            name="valid_geometry",
        ),
        UniqueConstraint("dataset_id", "object_type", "osm_id"),
        Index("ix_geospatial_features_geom", "geom", postgresql_using="gist"),
        Index("ix_geospatial_features_categories", "categories", postgresql_using="gin"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("geospatial_datasets.id"), index=True)
    object_type: Mapped[str] = mapped_column(String(8))
    osm_id: Mapped[int] = mapped_column(BigInteger)
    categories: Mapped[list] = mapped_column(JSONB)
    geom: Mapped[object] = mapped_column(geometry("GEOMETRY"))
    tags: Mapped[dict] = mapped_column(JSONB)
    quality_flags: Mapped[list] = mapped_column(JSONB)
