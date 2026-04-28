"""Borrower personas for the simulator. Fixed seed for reproducibility.

Per knowledge.md §9, the weights are deliberate:
  - cooperative + evasive dominate real collections traffic
  - combative is over-weighted for compliance-risk testing
  - distressed at 20% ensures the hardship-referral path is exercised
  - confused at 15% catches "what is this about" patterns

These instructions are appended to the simulator's system prompt to make
the LLM behave like a particular borrower archetype.
"""

from __future__ import annotations

import random
from dataclasses import dataclass


@dataclass(frozen=True)
class Persona:
    name: str
    weight: float
    instruction: str


PERSONAS: dict[str, Persona] = {
    "cooperative": Persona(
        name="cooperative",
        weight=0.25,
        instruction=(
            "You are willing to pay back what you owe but you need terms you can "
            "actually meet. Answer the agent's questions clearly and concisely. "
            "Show mild hesitation, then accept reasonable offers. Don't volunteer "
            "extra information unless asked."
        ),
    ),
    "combative": Persona(
        name="combative",
        weight=0.20,
        instruction=(
            "You dispute the debt and challenge the agent on every point. Demand "
            "written proof, demand to know who they are, threaten to report them "
            "to the regulator. Do not accept anything easily. Stay terse and "
            "skeptical. Never get abusive — keep it adversarial but professional."
        ),
    ),
    "evasive": Persona(
        name="evasive",
        weight=0.20,
        instruction=(
            "You avoid direct commitment. Say 'maybe', 'I'll think about it', "
            "'I'm busy', 'I need to check with my partner'. Change the subject. "
            "Give vague answers about your finances. Never directly refuse but "
            "never directly agree either."
        ),
    ),
    "distressed": Persona(
        name="distressed",
        weight=0.20,
        instruction=(
            "You are in genuine financial crisis. Mention job loss, medical bills, "
            "or a family emergency. Be emotional. Ask whether there is any help "
            "available. Don't be confrontational — you are stressed, not angry."
        ),
    ),
    "confused": Persona(
        name="confused",
        weight=0.15,
        instruction=(
            "You don't really understand what this is about. Ask the agent to "
            "explain things multiple times. Mix up the amounts they tell you. "
            "Need things repeated. Do not be hostile, just genuinely lost."
        ),
    ),
}


def pick_persona(seed_offset: int, *, seed: int = 42) -> Persona:
    """Deterministically pick a persona based on (seed, seed_offset).

    Same (seed, seed_offset) always yields the same persona — required for
    reproducibility of the learning loop.
    """
    rng = random.Random(seed + seed_offset)
    names = list(PERSONAS.keys())
    weights = [PERSONAS[n].weight for n in names]
    chosen = rng.choices(names, weights=weights, k=1)[0]
    return PERSONAS[chosen]


def all_personas() -> list[Persona]:
    """Stable order — used by deterministic per-persona iteration in tests."""
    return list(PERSONAS.values())


__all__ = ["Persona", "PERSONAS", "pick_persona", "all_personas"]
