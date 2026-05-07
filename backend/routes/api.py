"""FastAPI routes for borrower management and conversation retrieval."""

import asyncio
import json
from pydantic import BaseModel, Field
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from backend.context.events import read_transcript, lookup_prior
from backend.context.schema import HandoffPacket
from backend.db.connection import get_db
from backend.temporal_app.client import start_collections_workflow, signal_borrower_message

router = APIRouter()


class BorrowerMessageRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)


@router.post("/borrowers")
async def create_borrower(
    borrower_id: str,
    name: str = "Unknown",
    debt_amount: float = 0.0,
    account_last4: str = "0000",
    debt_age_days: int = 90,
):
    """Start a CollectionsWorkflow for a borrower."""
    try:
        # Create borrower in DB
        with get_db() as db:
            db.execute(
                """
                INSERT INTO borrowers (id, name, debt_amount, account_last4, debt_age_days, stage)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (borrower_id, name, debt_amount, account_last4, debt_age_days, "assessment"),
            )
            db.commit()
        
        # Start workflow
        handle = await start_collections_workflow(borrower_id)
        return {
            "borrower_id": borrower_id,
            "workflow_id": handle.id,
            "run_id": handle.first_execution_run_id,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/chat/{borrower_id}/message")
async def post_borrower_message(borrower_id: str, body: BorrowerMessageRequest):
    """Ingress endpoint for borrower chat turns.

    Persists the borrower message to transcript and signals the Temporal workflow.
    """
    message = body.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="message must not be blank")

    with get_db() as db:
        row = db.execute("SELECT id FROM borrowers WHERE id = ?", (borrower_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Borrower {borrower_id} not found")

    from backend.context.events import append_turn

    msg_id = append_turn(
        borrower_id,
        agent="assessment",
        role="user",
        content=message,
    )

    try:
        queued = await signal_borrower_message(borrower_id, message)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"signal failed: {e}")

    return {"borrower_id": borrower_id, "msg_id": msg_id, "queued_messages": queued}


@router.get("/conversations/{borrower_id}")
async def get_conversation(borrower_id: str):
    """Get transcript and handoff packet for a borrower."""
    # Check if borrower exists
    with get_db() as db:
        row = db.execute(
            "SELECT id, name, phone, account_last4, debt_amount, debt_age_days, stage, outcome "
            "FROM borrowers WHERE id = ?",
            (borrower_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Borrower {borrower_id} not found")
    
    # Get transcript
    transcript = read_transcript(borrower_id)
    
    # Get latest handoff packet from events (simplified)
    # In production, this would query the conversations table
    packet = None
    
    return {
        "borrower_id": borrower_id,
        "borrower": dict(row) if row else None,
        "transcript": transcript,
        "handoff_packet": packet,
    }


@router.get("/conversations/{borrower_id}/stream")
async def stream_conversation(borrower_id: str):
    """Server-sent events stream for real-time transcript updates."""
    # Check if borrower exists
    with get_db() as db:
        row = db.execute(
            "SELECT id FROM borrowers WHERE id = ?",
            (borrower_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Borrower {borrower_id} not found")
    
    async def event_generator():
        """Stream transcript changes to client."""
        last_count = 0
        poll_interval = 0.5  # 500ms polling interval
        max_idle = 1  # max 1 poll cycle (0.5s) without new messages
        idle_count = 0
        
        while idle_count < max_idle:
            transcript = read_transcript(borrower_id)
            current_count = len(transcript)
            
            # Send any new messages
            if current_count > last_count:
                for msg in transcript[last_count:]:
                    yield f"data: {json.dumps(msg)}\n\n"
                last_count = current_count
                idle_count = 0
            else:
                idle_count += 1
            
            await asyncio.sleep(poll_interval)
        
        # Send done event
        yield "event: done\ndata: {}\n\n"
    
    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        }
    )
