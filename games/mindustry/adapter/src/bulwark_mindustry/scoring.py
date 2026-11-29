"""The Mindustry scorer: how a Mindustry observation becomes the run's scores (decision 0007).

    from bulwark_mindustry.scoring import MindustryScorer
    episode = run_episode(adapter, agent, scorer=MindustryScorer(), map="Fork", ...)

It has two scores, both better when higher, and a comparison reads them in this order:

- `waves_survived`: the observation's `wave.number` minus 1. A map starts at wave 1, and the
  number rises by 1 each time a wave runs, so this counts the waves that have run.
- `core_health`: the health of the team's core, from the observation's `core.health`, or 0 when
  the team has no core left, so `core` is null.

The observation is the one the adapter hands out, the object games/mindustry/protocol.md gives
under observe. The scorer checks it against the protocol before it reads it.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

from bulwark_core.scoring import Direction, ScoreSpec
from bulwark_mindustry import client

__all__ = ["SCORES", "MindustryScorer"]

SCORES = (
    ScoreSpec("waves_survived", Direction.HIGHER),
    ScoreSpec("core_health", Direction.HIGHER),
)
"""The scores, in the order a comparison reads them: waves first, then the core's health."""


class MindustryScorer:
    """The core's `Scorer` for Mindustry."""

    def scores(self) -> Sequence[ScoreSpec]:
        return SCORES

    def score(self, observation: bytes) -> Sequence[int | float]:
        """Return the waves survived and the core's health left, for this observation.

        Raises ValueError if the observation is not UTF-8 JSON, and ProtocolError if it is not
        the object the protocol gives.
        """
        parsed = client.parse_observation(json.loads(observation.decode("utf-8")))
        health = parsed.core.health if parsed.core is not None else 0.0
        return (parsed.wave.number - 1, health)
