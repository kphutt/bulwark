---
type: record
status: active
created: 2026-11-26
---

# bulwark archive

Closed work, newest first. Open work is in [bulwark-backlog.md](bulwark-backlog.md). Written only by the backlog step.

| # | Closed | Item | What wrapped up | Shipped in |
|---|---|---|---|---|
| <a id="bw-13"></a>BW-13 | 2026-11-14 | Protect the main branch | A pull request and the `verify` check, up to date, are required for everyone, admins included. Force-push and deletion are blocked. Code-owner review is off on purpose, because a sole owner cannot approve their own pull request. The default workflow token is read-only, and Actions cannot approve pull requests. An allowlist names the two actions in use, but it also allows every GitHub-owned action (BW-14). The repo has no secrets, and the private-repo fork settings send no secrets or write tokens to fork pull requests and run none of their workflows (BW-15 for the public flip). Still open: BW-2 and BW-12. | Repository settings, no pull request |
| <a id="bw-11"></a>BW-11 | 2026-11-10 | Scaffold the repo | Docs, per-folder licensing under REUSE, design plans, local checks and toolchain pins. | Pushed to `main` before branch protection, ending at [079dae9](https://github.com/kphutt/bulwark/commit/079dae9abf60ac910dcb8da87e3b6500d1e5adf2) |
