<!-- backlog-format: 4 -->
# bulwark notes

What git can't show: facts, and dated decisions, that are not a how-to (those go in `AGENTS.md` or `CONTRIBUTING.md`). A design decision with long reasoning still gets its own decision record in `docs/decisions/`, and its line here links to it. Written only by the backlog step.

- **The pre-merge reviewer's configuration lives outside this repo.** It is set up per repo by the maintainer, so the repo holds no trace of it (see BW-3).

## Decisions

- On 2026-11-29 the kit's Decide before measuring rule was kept. Data: two open rows run measurements, BW-71 (three loaded runs or a named cause) and BW-82 (a Windows timing under 60 s against 183 s measured). Cost: one more rule in the block. Revisit when BW-71 and BW-82 are both closed.
- 2026-11-29 — work toward "rows left before the first recorded end-to-end run (BW-68)"; path rows rank first — data: Next-step link count over bulwark-backlog.md → 3 (BW-62, BW-46, BW-68), down from 4 once BW-45 closed. To recount, start at BW-68 and follow every row ID in each Next step, counting each open row once, BW-68 included; the target is 0.
- 2026-11-29 — define BW-45 (scoring) before BW-62 (adapter lookup), and rank it first in Ready to build — data: Next-step links over bulwark-backlog.md → 3 open rows wait on BW-45 (BW-46, and BW-68 and BW-77 through BW-46), against 2 on BW-62 (BW-65, BW-68).
- 2026-11-29 — BW-46's target is `waves_run` at least 5 on Maze at seed 0, with `steps_per_decision` 600 and `max_steps` 60,000 — data: a do-nothing agent (actions `[]`) through `run_episode` with `MindustryScorer`, on Maze at seeds 0, 1 and 2 with `max_steps` 36,000 → `waves_run` 2, outcome loss, `core_health` 0 on all three seeds, each ended by the loss before the cap (the core fell at tick 23,168 on seed 0; the loop had asked for 23,400 steps). The wave timer, read by observing every 100 ticks on Maze at seed 0: wave 1 runs at tick 14,400, wave 2 at 21,600, and the countdown after each is 7,200 and keeps counting. So `waves_run` 5 comes at tick 43,200 and `waves_run` 6 at 50,400, both inside 60,000 steps if the core lives (the later waves are extrapolated from that fixed spacing, not run). The target is 3 waves above the baseline. That a script can hold the core that long is not yet shown.
- 2026-11-29 — BW-82's baseline is Windows-only — data: `pytest core/tests -q --durations=5` on Windows → 502 passed, 2 skipped in 183.15 s, the five slowest being `test_code_state.py` submodule tests at 9.9 to 14.7 s each; on Linux the same suite took 5.52 s (the PR #59 review).
