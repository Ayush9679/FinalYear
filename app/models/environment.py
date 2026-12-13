from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class EnvironmentalDataset(Base):
    __tablename__ = "environmental_datasets"
    __table_args__ = (
        CheckConstraint(
            "classification IN ('OBSERVED', 'FORECAST', 'REANALYSIS', 'MODEL_ESTIMATE')",
            name="classification",
        ),
        CheckConstraint("first_valid_at <= last_valid_at", name="valid_range"),
        CheckConstraint("jsonb_typeof(payload) = 'object'", name="payload_object"),
        Index("ix_environmental_datasets_product_time", "provider", "product", "first_valid_at"),
        Index("ix_environmental_datasets_initialization", "initialized_at"),
    )

    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    provider: Mapped[str] = mapped_column(String(20))
    product: Mapped[str] = mapped_column(String(40))
    classification: Mapped[str] = mapped_column(String(20))
    first_valid_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_valid_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    initialized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    payload: Mapped[dict] = mapped_column(JSONB)
