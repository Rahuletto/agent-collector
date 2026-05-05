"""Temporal client helpers. Used by FastAPI routes and CLI scripts to start
or signal workflows. The worker uses Client.connect directly.
"""

from __future__ import annotations

from temporalio.client import Client, WorkflowHandle

from backend import config
from backend.workflows.collections import CollectionsWorkflow


async def get_client() -> Client:
    return await Client.connect(config.TEMPORAL_HOST, namespace=config.TEMPORAL_NAMESPACE)


async def start_collections_workflow(borrower_id: str) -> WorkflowHandle:
    """Kick off CollectionsWorkflow for a borrower. Returns the handle."""
    client = await get_client()
    handle = await client.start_workflow(
        CollectionsWorkflow.run,
        borrower_id,
        id=f"collections-{borrower_id}",
        task_queue=config.TEMPORAL_TASK_QUEUE,
    )
    return handle


async def signal_borrower_message(borrower_id: str, message: str) -> int:
    """Signal an in-flight workflow with a borrower message.

    Returns the queued message count after signaling.
    """
    client = await get_client()
    handle = client.get_workflow_handle(workflow_id=f"collections-{borrower_id}")
    await handle.signal(CollectionsWorkflow.borrower_message, message)
    return await handle.query(CollectionsWorkflow.queued_message_count)
