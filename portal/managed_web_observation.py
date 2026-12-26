"""Last explicit, bounded first-party web-product observation."""

from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import DateTime, String, Text, or_, update
from sqlalchemy.orm import Mapped, mapped_column

from portal.db import Base


class ManagedWebObservation(Base):
    __tablename__ = "portal_managed_web_observations"

    product_key: Mapped[str] = mapped_column(String(24), primary_key=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime)
    payload_json: Mapped[str | None] = mapped_column(Text)

    @property
    def snapshot(self):
        return json.loads(self.payload_json) if self.payload_json else {}


def record(db, product, checked_at, payload):
    # Both product slots are created by the migration. A slower, earlier
    # concurrent request must not overwrite a newer observation.
    return db.execute(update(ManagedWebObservation).where(
        ManagedWebObservation.product_key == product,
        or_(ManagedWebObservation.checked_at.is_(None), ManagedWebObservation.checked_at <= checked_at),
    ).values(checked_at=checked_at, payload_json=json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"),
    ))).rowcount


def replace_snapshot(db, product, observed_at, previous_payload_json, payload):
    """Compare-and-swap a feature result without refreshing old aggregate counts."""
    return db.execute(update(ManagedWebObservation).where(
        ManagedWebObservation.product_key == product,
        ManagedWebObservation.checked_at == observed_at,
        ManagedWebObservation.payload_json == previous_payload_json,
    ).values(payload_json=json.dumps(payload, ensure_ascii=False, separators=(",", ":")))).rowcount
