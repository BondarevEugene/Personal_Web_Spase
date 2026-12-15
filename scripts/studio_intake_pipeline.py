"""Isolated intake acceptance: Graph Studio, GrowthLead and a durable sheet queue.

This pilot does not load the portal DB URL, run a Telegram bot, or call Google.
"""
from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import (
    URL,
    Column,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    select,
)
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from portal.models import GrowthLead
from scripts.studio_intake_pilot import SYNTHETIC, simulate_pilot

metadata = MetaData()
# Reuse the production lead schema on a separate, local database.
lead_table = GrowthLead.__table__.to_metadata(metadata)
queue = Table(
    "pilot_sheet_queue", metadata,
    Column("row_number", Integer, primary_key=True, autoincrement=True),
    Column("event_id", String(100), nullable=False, unique=True),
    Column("lead_id", ForeignKey(lead_table.c.id), nullable=False, unique=True),
    Column("status", String(16), nullable=False),
    Column("attempts", Integer, nullable=False, default=0),
    sqlite_autoincrement=True,
)
sheet_metadata = MetaData()
sheet = Table(
    "pilot_sheet_rows", sheet_metadata,
    Column("row_number", Integer, primary_key=True, autoincrement=False),
    Column("lead_id", String(36), nullable=False, unique=True),
    Column("topic", String(160), nullable=False),
)


def file_engine(path: Path):
    return create_engine(URL.create("sqlite", database=str(path)))


class PilotPipeline:
    """One test project and one reserved sheet; no production registration."""

    def __init__(self, directory: Path):
        self.crm = file_engine(directory / "pilot-crm.sqlite3")
        self.sheets = file_engine(directory / "pilot-sheet.sqlite3")
        metadata.create_all(self.crm)
        sheet_metadata.create_all(self.sheets)

    def close(self):
        self.crm.dispose()
        self.sheets.dispose()

    def accept(self, event_id: str, *, inputs: dict[str, str], choices: dict[str, int]) -> dict:
        if not event_id or len(event_id) > 100:
            raise ValueError("Invalid pilot event ID")
        simulation = simulate_pilot(inputs=inputs, choices=choices)
        if simulation["crm"] is None:
            return {"dialog": simulation["dialog"]["status"], "lead_id": None}

        payload = simulation["crm"]["payload"]
        with Session(self.crm) as db, db.begin():
            # Single-writer transaction: two deliveries cannot create competing leads.
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            previous = db.execute(select(queue).where(queue.c.event_id == event_id)).mappings().one_or_none()
            if previous is not None:
                return {"dialog": "completed", "lead_id": previous["lead_id"], "duplicate": True}
            lead = GrowthLead(
                name=payload["name"], contact=payload["contact"], topic=payload["topic"],
                message=payload["message"], source_path="/pilot/builder",
                utm_source="telegram", utm_medium="bot", utm_campaign="builder_pilot",
                telegram_status="not_configured",
            )
            db.add(lead)
            db.flush()
            db.execute(queue.insert().values(event_id=event_id, lead_id=lead.id, status="pending"))
            return {"dialog": "completed", "lead_id": lead.id, "duplicate": False}

    def progress(self, lead_id: str) -> dict | None:
        with self.crm.connect() as conn:
            job = conn.execute(select(queue).where(queue.c.lead_id == lead_id)).mappings().one_or_none()
            if job is None:
                return None
            return {key: job[key] for key in ("lead_id", "row_number", "status", "attempts")}

    def local_sheet_write(self, row_number: int, lead_id: str, topic: str):
        """Model stable-row overwrite, not Google Sheets append."""
        with self.sheets.begin() as conn:
            row = insert(sheet).values(row_number=row_number, lead_id=lead_id, topic=topic)
            conn.execute(row.on_conflict_do_update(
                index_elements=[sheet.c.row_number],
                set_={"topic": row.excluded.topic},
                where=sheet.c.lead_id == row.excluded.lead_id,
            ))
            if conn.execute(select(sheet.c.lead_id).where(sheet.c.row_number == row_number)).scalar_one() != lead_id:
                raise ValueError("Reserved row is already occupied")

    def deliver(self, lead_id: str, *, writer: Callable[[int, str, str], None] | None = None) -> dict | None:
        """Try once and record status. An uncertain response can be retried safely."""
        write = writer or self.local_sheet_write
        with Session(self.crm) as db, db.begin():
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            job = db.execute(select(queue).where(queue.c.lead_id == lead_id)).mappings().one_or_none()
            if job is None:
                return None
            if job["status"] != "delivered":
                lead = db.get(GrowthLead, lead_id)
                if lead is None:
                    raise RuntimeError("Missing lead for queued export")
                outcome = "delivered"
                try:
                    # Export the lead reference and topic only; no contact or description.
                    write(job["row_number"], lead.id, lead.topic)
                except (OSError, ValueError):
                    outcome = "retry"
                db.execute(queue.update().where(queue.c.lead_id == lead_id).values(
                    status=outcome, attempts=job["attempts"] + 1,
                ))
        return self.progress(lead_id)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulate-timeout", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="omni-intake-") as directory:
        path = Path(directory)
        flow = PilotPipeline(path)
        attempt = {"inputs": SYNTHETIC, "choices": {"welcome": 0, "consent": 0}}
        lead_id = flow.accept("demo-update-1", **attempt)["lead_id"]
        initial = flow.progress(lead_id)

        def lost_ack(row: int, saved: str, topic: str):
            flow.local_sheet_write(row, saved, topic)
            raise TimeoutError("Test only")

        first = flow.deliver(lead_id, writer=lost_ack if args.simulate_timeout else None)
        flow.close()
        flow = PilotPipeline(path)
        try:
            duplicate = flow.accept("demo-update-1", **attempt)["duplicate"]
            final = flow.deliver(lead_id)
            with flow.sheets.connect() as conn:
                rows = conn.execute(select(sheet.c.row_number)).scalars().all()
            print(json.dumps({
                "mode": "isolated", "initial": initial, "first": first, "after_restart": final,
                "duplicate_ignored": duplicate, "sheet_rows": rows,
            }, ensure_ascii=False, indent=2))
        finally:
            flow.close()


if __name__ == "__main__":
    main()
