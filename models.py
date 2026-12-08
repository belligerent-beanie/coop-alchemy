"""The base classes for the game's strictly shaped objects (Pydantic).

Authored: for files a person writes (the recipe book, the challenge pool). Nothing is converted (the text "2" is not the number
2), a field nobody knows is refused, so a typo cannot pass unnoticed, and a loaded object cannot be changed.

Records the server writes about players need the opposite rule for unknown fields (keep them, so that older code never erases what
newer code wrote); that base class arrives with the first such record. See DESIGN_models.md.
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class Authored(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
