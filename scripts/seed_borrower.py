"""Seed a test borrower and start a CollectionsWorkflow for them.

Usage:
    uv run python scripts/seed_borrower.py [BORROWER_ID]

Requires:
  - temporal server start-dev   (running on localhost:7233)
  - the worker:  uv run python -m backend.temporal_app.worker
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path

# Allow `uv run python scripts/seed_borrower.py` from any cwd.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.db.connection import get_db
from backend.temporal_app.client import start_collections_workflow


def upsert_borrower(borrower_id: str) -> None:
    with get_db() as db:
        db.execute(
            "INSERT OR IGNORE INTO borrowers "
            "(id, name, phone, account_last4, debt_amount, debt_age_days) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (borrower_id, "Jane Doe", "+15555550100", "4321", 8420.50, 92),
        )


async def main(borrower_id: str) -> None:
    upsert_borrower(borrower_id)
    handle = await start_collections_workflow(borrower_id)
    print(f"started workflow: id={handle.id}, run_id={handle.first_execution_run_id}")
    result = await handle.result()
    print(f"workflow result: {result}")


if __name__ == "__main__":
    bid = sys.argv[1] if len(sys.argv) > 1 else f"B-{uuid.uuid4().hex[:8]}"
    asyncio.run(main(bid))
