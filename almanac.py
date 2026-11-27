"""The Almanac: everything a player has found, and the level its size gives.

An account's Almanac is its Solo collection plus the Prize Elements it has won, kept in solo.json (see solo.py). It grows by
playing Solo, by combinations made in shared games from ingredients already in it, and by prize challenges. Its size counts the
starting elements; the level is shown to the people you play with. See DESIGN_challenges.md.
"""
from __future__ import annotations

import math

STARTING_SIZE = 4   # a new player: the four starting elements


def level(size: int) -> int:
    """Level 1 for a new player; each level needs two more finds than the one before (9 elements: 2, 25: 4, 100: 9)."""
    return max(1, math.isqrt(max(size, 0)) - 1)
