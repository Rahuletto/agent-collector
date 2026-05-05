"""Assessment activity — runs the assessment agent chat loop.

Returns the full transcript and a flag indicating if the borrower responded.
"""

from __future__ import annotations

from temporalio import activity

from backend.agents.assessment import run_assessment_chat


@activity.defn(name="run_assessment")
async def run_assessment(borrower_id: str) -> dict:
    activity.logger.info(f"run_assessment for {borrower_id}")
    
    # Get borrower info from DB
    from backend.db.connection import get_db
    with get_db() as db:
        row = db.execute(
            "SELECT name, account_last4, debt_amount, debt_age_days FROM borrowers WHERE id = ?",
            (borrower_id,),
        ).fetchone()
    
    borrower_info = dict(row) if row else {}
    
    # Run the assessment chat loop (wait up to 60 seconds for borrower input)
    # 2 turns = 1 agent greeting + 1 agent question, gives time for 1-2 borrower responses
    transcript = run_assessment_chat(
        borrower_id, 
        borrower_info=borrower_info,
        max_turns=2, 
        temperature=0.7
    )
    
    return {
        "borrower_id": borrower_id,
        "transcript": transcript,
        "no_response": len(transcript) == 0,
    }
