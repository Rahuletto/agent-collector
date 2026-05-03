"""HandoffPacket — the typed contract passed between agents at modality switches.

Per AGENTS.md §2:
  - Critical fields (identity, debt, hardship_flag, explicit_refusal, stage) are
    *never* dropped. Anything else is droppable in priority order by the
    compressor when the rendered packet exceeds 500 tokens.
  - The schema is the data shape. The token-efficient *rendering* lives in
    `context/compressor.py`. Keep this file readable; render is where bytes matter.
  - Per-field confidence is a sparse override dict. Default is "high" — fields
    not listed in `confidence` are confident. This saves tokens vs. tagging
    every field.
  - `quotes` carry tone the structured fields can't preserve. Capped at 2
    verbatim snippets, ≤200 chars each (enforced).

This module owns no I/O. Reading and writing happens in `context/events.py`
and `context/compressor.py`.
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator




class Confidence(str, Enum):
    high = "high"
    medium = "medium"
    low = "low"


class EmotionalState(str, Enum):
    cooperative = "cooperative"
    combative = "combative"
    evasive = "evasive"
    distressed = "distressed"
    confused = "confused"
    unknown = "unknown"


class IncomeBand(str, Enum):
    unknown = "unknown"
    under_1500 = "<1500"
    band_1500_3000 = "1500-3000"
    over_3000 = ">3000"


class EmploymentStatus(str, Enum):
    employed = "employed"
    unemployed = "unemployed"
    self_employed = "self-employed"
    unknown = "unknown"


class Stage(str, Enum):
    assessment = "assessment"
    resolution = "resolution"




class Quote(BaseModel):
    """A verbatim snippet preserved for tone. Short on purpose."""
    model_config = ConfigDict(str_strip_whitespace=True)

    speaker: str = Field(..., pattern="^(borrower|agent)$")
    text: str = Field(..., min_length=1, max_length=200)




class HandoffPacket(BaseModel):
    """The structured payload pushed into the next agent's system prompt.

    NOT the source of truth — that's the events table + the raw transcript.
    This is a derived view computed at handoff time.
    """
    model_config = ConfigDict(use_enum_values=True, extra="forbid")

    identity_verified: bool
    borrower_name: str = Field(..., min_length=1, max_length=80)
    account_last4: str = Field(..., pattern=r"^\d{4}$")
    debt_amount: float = Field(..., ge=0)
    debt_age_days: int = Field(..., ge=0)
    hardship_flag: bool = False
    explicit_refusal: bool = False
    income_band: IncomeBand = IncomeBand.unknown
    employment_status: EmploymentStatus = EmploymentStatus.unknown
    emotional_state: EmotionalState = EmotionalState.unknown
    offer_made: str | None = None
    offer_accepted: bool | None = None
    objections_raised: list[str] = Field(default_factory=list)
    borrower_final_position: str | None = None
    quotes: list[Quote] = Field(default_factory=list, max_length=2)
    confidence: dict[str, Confidence] = Field(default_factory=dict)
    stage_completed: Stage

    @field_validator("quotes")
    @classmethod
    def _at_most_two_quotes(cls, v: list[Quote]) -> list[Quote]:
        if len(v) > 2:
            raise ValueError("at most 2 quotes per packet (token budget)")
        return v


# Fields the compressor must never drop, in stable order.
# Lives here so any code that needs the contract reads one source.
CRITICAL_FIELDS: tuple[str, ...] = (
    "identity_verified",
    "borrower_name",
    "account_last4",
    "debt_amount",
    "debt_age_days",
    "hardship_flag",
    "explicit_refusal",
    "stage_completed",
)

# Drop order when the packet exceeds 500 tokens. First entry drops first.
DROP_ORDER: tuple[str, ...] = (
    "quotes",
    "objections_raised",
    "emotional_state",
    "employment_status",
    "income_band",
    "borrower_final_position",
    "offer_accepted",
    "offer_made",
    "confidence",
)
