---
type: record
status: active
created: 2026-11-29
---

# A pack declares ranked scores, and two runs compare on the outcome, then the scores in order

## Status

Accepted

## Context

The roadmap's fourth stage asks for one thing: compare two runs. To do that, the core needs to know what a run scored, and how to tell which of two runs did better. Each game scores differently. Mindustry counts the waves that have run and the core's health. Another game might count time to a goal, where lower is better. The core must not hold game terms, so a game's scores must reach it as names and numbers only.

Earlier decisions left four gaps.

- [Decision 0006](0006-an-ended-step-carries-the-final-observation-and-the-outcome.md) put the outcome, a win or a loss, in the loop's result. It left it out of the event log, to be added beside the scores as a new log version.
- [Decision 0004](0004-a-json-run-record-and-a-json-lines-event-log.md) writes `run.json` once, at the start of the run, before any score exists. So the scores cannot go in the record without breaking that rule. It also says that every change to a file's content adds 1 to its version, and that the core keeps a reader for every version `main` has written.
- The architecture doc's table of what belongs in the core lists "scoring and outcome: the shape of a result and how two results compare". Its table of what belongs in a pack lists "score functions: how the game's state becomes the named scores".
- The core never reads inside an observation. Only the pack can turn one into a number.

### What this repo's code shows

- `core/src/bulwark_core/loop.py` logs every observation it hands the agent, then the final one when the ending step gives one, then an `end` entry with the reason `done`, `stopped` or `error`. So the last logged observation is always the latest state the run saw, and the loop holds it when it writes `end`.
- `core/src/bulwark_core/events.py` reads strictly: a field the version does not define is an error. Its `end` entry held `reason` and `message` only. Its header check accepted exactly one format value.
- `core/src/bulwark_core/runs.py` writes `run.json` with a temporary file and a rename, once, and never again.
- `games/mindustry/protocol.md`, under observe, gives the two inputs of the Mindustry scores. `wave.number` is an integer: "A map starts at wave 1, and the number rises by 1 each time a wave runs." `core` is an object with a number `health`, and "it is `null` when the team has no core left". `bulwark_mindustry.client.parse_observation` reads both, as `Observation.wave.number` (an int of 0 or more) and `Observation.core` (a `Core` with a float `health`, or None).
- In a real game over, checked by the game-over integration test, the final observation has `core` null, so "core health left" must be 0 there, not missing.

### Prior art

How a result is shaped:

- **Gymnasium's `RecordEpisodeStatistics`** puts one dictionary in `info["episode"]` at the end of an episode: `r`, the cumulative reward, `l`, the episode length, and `t`, the time since the episode began. An environment reduces every goal to one reward, and the wrapper adds the length beside it. It records numbers, but says nothing about which way each one is better.
- **Optuna's `create_study`** takes `directions`, "a sequence of directions during multi-objective optimization", each `"minimize"` or `"maximize"`. So each objective is declared with the way it is better, in order. For more than one objective, `Study.best_trial` raises an error, and `Study.best_trials` returns the trials "located at the Pareto front": the ones no other trial beats on every objective. That is a set, not an order.

How two results are ranked:

- **ICPC contests** rank teams on the number of problems solved, and among teams that solved the same number, on the lower penalty time. The NWERC 2006 scoring page adds a last tie-breaker, the time of the latest correct submission. Each rule counts only when every rule above it ties: a lexicographic order. One measure is higher-better and the next lower-better, and no weights are needed, since a team that solved more always ranks higher.
- **A weighted sum** of the scores gives one number to sort on, as an environment's reward does. But it needs a weight for every score, the weights change the ranking, and no run record holds them. It also lets enough core health make up for a wave not survived.
- **A Pareto front**, as Optuna's `best_trials` gives, never ranks two runs where each is better on one score. A comparison that may answer "neither" cannot pick the better of two runs, which is what the roadmap asks.

### Options

1. **One number per run.** The pack turns the state into a single score. It is simple, but a pack must then pick weights, which hide in its code, and a person reading the log sees only the total.
2. **Named scores, each with a direction, ranked in the pack's order, after the outcome.** The pack lists its scores most important first. The core compares two runs lexicographically, as ICPC does.
3. **Named scores, compared on the Pareto front.** It is the most neutral, but it often cannot decide, so it does not answer "which run did better".

Where the scores live:

1. **In `run.json`.** Decision 0004 writes the record once, before any score exists, so this would need a second write or a new record file.
2. **In the event log's `end` entry**, as a new log version. The end is written once, when the run's last state is known, and the log is append-only.

## Data

`2026-11-29 — a pack declares named scores with a direction, and the core ranks two runs on the outcome, then lexicographically on the scores in the pack's order — data: 2 of the 2 ranking schemes surveyed that always decide (ICPC, and a weighted sum) are a total order, and only the lexicographic one needs no weights the record does not hold; Optuna's Pareto front leaves some pairs unranked; Optuna declares a direction per objective, Gymnasium does not; the Mindustry protocol gives wave.number from 1 and a core that is null once it falls.`

`2026-11-29 — the Mindustry wave score is named waves_run, and is not reduced by one on a loss — data: this record ranks runs on the outcome first, so a run that lost already ranks below every run that did not, and subtracting the wave that destroyed the core would count the loss twice.`

## Decision

A pack passes the run loop a scorer. The scorer lists its scores, each with a name and a direction, and turns an observation into one number per score. The loop scores the last observation it logged, and writes the scores and the outcome in the event log's `end` entry, as version 2 of the log. Two runs compare on the outcome first, then on each score in the pack's order, and the first one that differs decides.

### The scorer

```python
class Direction(StrEnum):
    HIGHER = "higher"
    LOWER = "lower"


@dataclass(frozen=True)
class ScoreSpec:
    name: str
    direction: Direction


class Scorer(Protocol):
    def scores(self) -> Sequence[ScoreSpec]: ...
    def score(self, observation: bytes) -> Sequence[int | float]: ...
```

- `run_episode` takes the scorer as a required argument, `scorer=`. It checks the list before `reset`: at least one score, each a non-empty name no other score has, and a direction. A bad list raises `ValueError`, and nothing starts.
- `score` returns one number per score, in the list's order. Each is an integer within 2^53 − 1, or a finite float, so it reads back from the log as the same number (RFC 8259 §6, as decision 0004 applies to the seed). The wrong count, or a value outside that, is an error, which ends a recorded run with the reason `error`.
- The loop scores once, when the run ends or stops, on the last observation it logged. That is the final observation when the ending step gave one, else the last observation the agent saw. A scorer that reads only an observation cannot score what the log does not hold, so a repeat of the run gives the same scores from the same log.
- The scores are in the loop's result, `Episode.scores`, too.
- The order of the list is the pack's choice, most important first. Changing it, or a name or a direction, makes old and new runs incomparable, which `compare_runs` reports.

### The Mindustry scorer

`bulwark_mindustry.scoring.MindustryScorer` has two scores, both higher is better, in this order:

| Name | Value |
|---|---|
| `waves_run` | `wave.number` minus 1: the waves that have run, since a map starts at wave 1 |
| `core_health` | `core.health`, or 0 when `core` is null, as it is once the core falls |

It reads the observation with the pack's strict JSON decoder, which refuses a repeated member and NaN as a reply's decoder does, then with its own `parse_observation`, so the core never sees a wave or a core. Waves come first, so one more wave always counts for more than any amount of health.

On a loss, `waves_run` counts the wave that destroyed the core, so the score is named for what it counts, the waves that ran, not the waves survived. It does not subtract that wave: a comparison already ranks a loss below every other outcome.

### Event log version 2

The header's format is `bulwark-events/2`. Every kind is as in version 1, except `end`, whose fields depend on its reason:

| `reason` | Fields |
|---|---|
| `done` | `reason`, `message`, `scores`, `outcome` |
| `stopped` | `reason`, `message`, `scores` |
| `error` | `reason`, `message` |

- `scores` is a list, in the scorer's order, of `{"name": <string>, "direction": "higher" or "lower", "value": <number>}`. It holds at least one score, and no name twice.
- `outcome` is `"win"`, `"loss"` or `null`. It is null when the game decided neither, or when the episode ended between two calls, which gives no outcome.
- A `stopped` run has no outcome, because the game did not end it. The loop stops a run at its step limit, and a person can stop one.
- An `error` end holds neither: the run's last state may be what failed.
- The reader is strict, as decision 0004 sets: an `end` must hold exactly the fields its reason has here. A `bulwark-events/1` log still reads, with the version 1 rules, and its `end` entries have no scores and no outcome. The writer writes only version 2.

```json
{"seq":9,"step":30,"t":1.2,"kind":"end","reason":"done","message":null,"scores":[{"name":"waves_run","direction":"higher","value":3},{"name":"core_health","direction":"higher","value":2875.0}],"outcome":"loss"}
```

`run.json` does not change: it stays `bulwark-run/1`, written once.

### Comparing two runs

`bulwark_core.scoring.compare_runs(a, b)` reads two run folders and returns a `Comparison`: which run is better, `"a"`, `"b"` or none on a tie, what decided it, `"outcome"`, `"score"` or `"tie"`, and the deciding score's name when a score decided.

1. **The outcome.** A win ranks above no outcome, and no outcome above a loss. A stopped run has no outcome, so it ranks between a win and a loss.
2. **The scores, in the pack's order.** The first score whose two values differ decides, by its direction. Values are compared exactly, with no tolerance.
3. **A tie** when the outcome and every score are equal.

It refuses, with `ComparisonError`, two runs with a different game, a different map, or a different list of scores: their names, directions or order. It refuses a run whose log has no scores: one with no `end` entry, one that ended with `error`, and a version 1 log. It compares runs with different seeds and settings, since comparing them is the point. `read_scores(folder)` returns one run's result alone.

## Rejected

- **One number per run.** The weights would hide in pack code, and a person could not see why one run beat another.
- **A Pareto comparison.** It cannot always answer which run did better, which is the question the roadmap asks.
- **The scores in `run.json`.** The record is written once, before the run, by decision 0004. A second write, or a second record file, would break that rule for data the log can hold.
- **Scoring every observation.** It would cost a pack's scorer one parse per step, about 50 ms for a Mindustry observation at its largest, for a number only the end needs. A pack can score any logged observation later from the log.
- **A tolerance for equal floats.** It would need a number per score that no record holds, and a tolerance makes the order intransitive. Exact equality matches how the scores were written.

## Consequences

- Every call to `run_episode` passes a scorer. A pack ships one beside its adapter, as `bulwark_mindustry` does.
- The event log is version 2, and its reader reads version 1 too. A later change to the `end` entry is version 3.
- A scripted agent's target can be stated as a score, such as `waves_run` of at least some number, and a run's folder proves it.
- Comparing runs across packs, or across score lists, is refused, not guessed. A pack that changes its scores makes its older runs incomparable with its newer ones.
- The outcome ranks above every score, so a won run always beats a lost one, whatever their scores.

## Sources

- Gymnasium, `RecordEpisodeStatistics` and the `episode` dictionary of `r`, `l` and `t`: <https://gymnasium.farama.org/api/wrappers/misc_wrappers/>
- Optuna, `create_study` and its `directions`: <https://optuna.readthedocs.io/en/stable/reference/generated/optuna.create_study.html>
- Optuna, `Study.best_trial` for one objective and `Study.best_trials` on the Pareto front: <https://optuna.readthedocs.io/en/stable/reference/generated/optuna.study.Study.html>
- NWERC 2006, the scoring and scoreboard of an ICPC contest (problems solved, then the lower score, then the latest correct submission): <https://www.csc.kth.se/contest/nwerc/2006/results/scoring.html>
- Kattis, an ICPC-style contest's rules (a lower penalty score ranks higher among equal solves): <https://open.kattis.com/contests/i3wkz6/rules>
- RFC 8259, JSON: §6 on numbers that read back the same across tools: <https://www.rfc-editor.org/rfc/rfc8259#section-6>
