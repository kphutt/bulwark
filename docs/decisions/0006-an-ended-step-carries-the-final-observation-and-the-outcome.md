---
type: record
status: active
created: 2026-11-29
---

# An ended step carries the final observation and the outcome

## Status

Accepted

## Context

The adapter interface lets a caller call only `capabilities` or `reset` after a step that ended the episode. `observe` and `act` raise `EpisodeEndedError` once the episode is over, so the interface never hands back another episode's data. The [architecture doc](../design/architecture.md#how-an-episode-ends) sets out why.

That rule left a gap. The run loop logs an observation after every step, but after the step that ends the episode it has no way to get one. The run then has no record of how it ended, which is the state a reader most wants to see. The interface also had no way to say whether the agent won or lost.

There were two ways to close the gap.

1. **`StepResult` carries the final observation.** The pack reads the final state inside the step that ended the episode, and hands it back with the result.
2. **One final `observe` is allowed after an ended step.** `EpisodeEndedError` would then allow `capabilities`, `reset` and one `observe`.

### What this repo's code shows

- `core/src/bulwark_core/adapter.py`: `EpisodeEndedError` covers `observe` and `act`, and `StepResult` held only `ended`. An episode can end between two calls, for example when the server's console loads another map. Option 2 would have to undo part of that rule: after an end, `observe` would sometimes work and sometimes raise, and the caller could not tell in advance which.
- The Mindustry plugin reports a game over in the step reply, as `game_over` and `winner`, and stops the step at the tick the game ended in ([protocol reference](../../games/mindustry/protocol.md#when-the-game-ends)). After a game over it keeps the map loaded and paused until the next `reset`. So the pack can read the final state with one more observe, inside its own `step`, before anything else can change the map.
- The plugin also ends a step with the `-32001` error when the map ends or another map loads part way through. Then the final state is gone in both options. So in both, the final observation must be allowed to be missing.
- The architecture doc's capabilities say a game that cannot pause can end an episode at any moment. Under option 2, the state such a game returns to a later `observe` is the state at that later moment, not the state the episode ended in. Only the code that saw the end can read the state closest to it.
- The `winner` is a team name, which is a game term the core must not hold. Only the pack can turn it into a win or a loss for the agent's own team.

### Prior art

- **Gymnasium.** `Env.step` returns `(observation, reward, terminated, truncated, info)`, and the observation of the step that ends the episode is the final one. Gymnasium's vector environments show what it costs to lose it: in "same-step" autoreset the step returns the next episode's first observation, so the final one moves into `info["final_obs"]`, and the autoreset deep dive notes that bootstrapping on truncation needs that true last observation. Gymnasium 1.0 made "next-step" autoreset the default, which returns the final observation from the step itself.
- **dm_env.** `step` returns a `TimeStep` whose `step_type` is `FIRST`, `MID` or `LAST`. The `LAST` time step carries an observation like any other. A `step` after `LAST` starts a new episode and ignores its action, so nothing reads the old episode after its end.
- **PySC2.** Its environment builds the `LAST` time step from the game's final observation, and reads each player's result from it: victory, defeat, tie or undecided, as 1, -1, 0 and 0. In real-time mode, "the number of game loops advanced with each call to step() won't necessarily match the step_mul specified".
- **PettingZoo.** Its AEC API is the one model close to option 2: an agent that has terminated still gets `env.last()`, which returns its observation and flags, and must then step with the action `None`. That suits a turn-based game where nothing moves between calls. It does not fit an episode that can end between calls, or a game that cannot pause.

### Data

`2026-11-29 — the step that ends an episode returns its final observation and outcome — data: Gymnasium, dm_env and PySC2 return the final observation from the ending step (3 of the 4 APIs surveyed); Mindustry's plugin keeps the map loaded after a game over, so the pack can read it inside step; a map that ends mid-step loses the state under either option.`

## Decision

`StepResult` carries the final observation and the outcome. The rule after an ended step stays as it was: the caller calls only `capabilities` or `reset`.

```python
class Outcome(StrEnum):
    WIN = "win"
    LOSS = "loss"


@dataclass(frozen=True)
class StepResult:
    ended: bool
    observation: bytes | None = None  # the final observation, in the pack's schema
    outcome: Outcome | None = None  # the win or loss the game decided
```

- A step that ended the episode sets `observation` to the state the episode ended in, when the pack can still read it, and `outcome` to the win or loss, when the game decided one. Each is None otherwise, such as when the map went away or another map loaded.
- A step that did not end the episode sets neither, and refuses to be built with either. The caller observes as before.
- Only the step that ends the episode carries them. A later step reports `ended` alone.
- Both fields default to None, so an adapter that cannot tell still fits the interface.
- The outcome holds only a win or a loss for the agent. The pack maps its game's result to one of them. A tie, or a game that ended with no winner, is None until a pack needs a third value, which needs a new record.
- The Mindustry adapter sets `outcome` to a win when the step reply's `winner` is the team its reset observation named. When the winner is `derelict`, the team the plugin names when no team is left, no team won, so the outcome is None. Any other winner is a loss. On a game over it observes once more, inside `step`, for the final observation. If that observe finds the map ended or changed, the observation is None and the outcome stands. On a `-32001` error or a tick that went back, both are None.

## Rejected

- **One final `observe` after an ended step.** It would weaken `EpisodeEndedError`'s one rule. It cannot promise the final state on a game that cannot pause, or once the map has changed. It would also leave the outcome with no place in the interface, since `observe` returns only the pack's bytes.
- **The final observation on every step.** `StepResult` could carry an observation on every step, as Gymnasium and dm_env do. A Mindustry observe reply can reach the bridge's largest body of 16 MiB, and about 50 ms, while the speed benchmark times steps of 10,000 ticks that need no observation. So the interface keeps `observe` separate, and only the ending step carries one.
- **The outcome inside the observation.** The protocol keeps a game over out of the observation on purpose, so that an observation stays a picture of the state that a run compares byte for byte. The core also could not read the outcome from the pack's bytes.

## Consequences

- The core loop logs the final observation, when there is one, as an `observation` entry after the last `step` entry, then the `end` entry. Event log version 1 already allows this, so the format does not change.
- The outcome is in the loop's result, but not in the event log or the run record. Version 1 of the log has no field for it. Adding it, beside the scores, is a new log version under [decision 0004](0004-a-json-run-record-and-a-json-lines-event-log.md), and that work belongs with scoring.
- Every pack's adapter now decides how its game's end maps to a win or a loss. A pack that cannot tell leaves the outcome None.
- The Mindustry adapter makes one more bridge call on a game over. It makes none on a step that did not end the episode.

## Sources

- Gymnasium, `Env.step` and its five return values: <https://gymnasium.farama.org/api/env/>
- Farama, a deep dive on vector environment autoreset modes and the final observation: <https://farama.org/Vector-Autoreset-Mode>
- Gymnasium 1.0.0 alpha 1 release notes, the change to next-step autoreset: <https://github.com/Farama-Foundation/Gymnasium/releases/tag/v1.0.0a1>
- dm_env, `TimeStep`, `StepType` and `step` after `LAST`: <https://github.com/google-deepmind/dm_env/blob/master/dm_env/_environment.py>
- PySC2, the environment's outcome from `player_result`, and real-time mode: <https://github.com/google-deepmind/pysc2/blob/master/pysc2/env/sc2_env.py>
- PettingZoo, the AEC API and `env.last()` for a terminated agent: <https://pettingzoo.farama.org/api/aec/>
