<!-- backlog-format: 3 -->
# bulwark notes

What git can't show: facts that are neither a design decision (those go in `docs/decisions/`; dated decision lines backed by data go here) nor a how-to (those go in AGENTS.md). Written only by the backlog step.

- **The pre-merge reviewer's configuration lives outside this repo.** It is set up per repo by the maintainer, so the repo holds no trace of it (see BW-3).

## Decisions

- 2026-11-29 — work toward "rows left before the first recorded end-to-end run (BW-68)"; path rows rank first — data: Next-step link count over bulwark-backlog.md → 4 (BW-62, BW-45, BW-46, BW-68), down from 6 once BW-44 and BW-43 closed. To recount, start at BW-68 and follow every row ID in each Next step, counting each open row once, BW-68 included; the target is 0.
- 2026-11-29 — define BW-45 (scoring) before BW-62 (adapter lookup), and rank it first in Ready to build — data: Next-step links over bulwark-backlog.md → 3 open rows wait on BW-45 (BW-46, and BW-68 and BW-77 through BW-46), against 2 on BW-62 (BW-65, BW-68).
