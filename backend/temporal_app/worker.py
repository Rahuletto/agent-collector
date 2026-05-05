"""Temporal worker. Polls the task queue and runs workflows + activities.

Run with:  uv run python -m backend.temporal_app.worker
Requires:  temporal server start-dev   (running on localhost:7233)
"""

from __future__ import annotations

import asyncio
import logging

from temporalio.client import Client
from temporalio.worker import Worker

from backend import config
from backend.activities.assessment import run_assessment
from backend.activities.compress import compress_to_packet
from backend.activities.final_notice import run_final_notice
from backend.activities.resolution import run_resolution
from backend.workflows.collections import CollectionsWorkflow

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("worker")


async def main() -> None:
    log.info(f"connecting to Temporal at {config.TEMPORAL_HOST} (ns={config.TEMPORAL_NAMESPACE})")
    client = await Client.connect(config.TEMPORAL_HOST, namespace=config.TEMPORAL_NAMESPACE)

    worker = Worker(
        client,
        task_queue=config.TEMPORAL_TASK_QUEUE,
        workflows=[CollectionsWorkflow],
        activities=[run_assessment, run_resolution, run_final_notice, compress_to_packet],
    )
    log.info(f"worker started on task queue '{config.TEMPORAL_TASK_QUEUE}'")
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())
