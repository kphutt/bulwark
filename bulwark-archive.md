---
type: record
status: active
created: 2026-11-26
---

# bulwark archive

Closed work, newest first. Open work is in [bulwark-backlog.md](bulwark-backlog.md). Written only by the backlog step.

| # | Closed | Item | What wrapped up | Shipped in |
|---|---|---|---|---|
| <a id="bw-48"></a>BW-48 | 2026-11-26 | Add a code of conduct | Not needed: the repo has one maintainer and takes no outside issues or pull requests yet. | Dropped in the backlog step, no pull request |
| <a id="bw-20"></a>BW-20 | 2026-11-26 | Add issue forms | Not needed: the repo has one maintainer and takes no outside issues or pull requests yet. | Dropped in the backlog step, no pull request |
| <a id="bw-18"></a>BW-18 | 2026-11-26 | Add a security policy | Folded into BW-37, because at the public flip `SECURITY.md` only points at private vulnerability reporting. | Merged into BW-37 in the backlog step, no pull request |
| <a id="bw-3"></a>BW-3 | 2026-11-26 | Set up the pre-merge reviewer | The reviewer runs when the maintainer or Dependabot opens a pull request, and it reviewed PR #1 and PR #2. Its settings live outside this repo. | Repository setup outside this repo, confirmed on [#2](https://github.com/kphutt/bulwark/pull/2) |
| <a id="bw-1"></a>BW-1 | 2026-11-26 | Add the verify workflow and Dependabot | One job runs the local push-stage hooks on every pull request and every push to main, and Dependabot covers GitHub Actions and the pre-commit hooks with a 7-day cooldown. | [#1](https://github.com/kphutt/bulwark/pull/1) ([c0b500a](https://github.com/kphutt/bulwark/commit/c0b500a0f3b80214bc7d37171a4c819297b92426)) |
| <a id="bw-13"></a>BW-13 | 2026-11-14 | Protect the main branch | A pull request and the `verify` check, up to date, are required for everyone, admins included. Force-push and deletion are blocked. Code-owner review is off on purpose, because a sole owner cannot approve their own pull request. The default workflow token is read-only, and Actions cannot approve pull requests. An allowlist names the two actions in use, but it also allows every GitHub-owned action (BW-14). The repo has no secrets, and the private-repo fork settings send no secrets or write tokens to fork pull requests and run none of their workflows (BW-15 for the public flip). Still open: BW-2, BW-12, BW-14 and BW-15. | Repository settings, no pull request |
| <a id="bw-11"></a>BW-11 | 2026-11-10 | Scaffold the repo | Docs, per-folder licensing under REUSE, design plans, local checks and toolchain pins. | Pushed to `main` before branch protection, ending at [079dae9](https://github.com/kphutt/bulwark/commit/079dae9abf60ac910dcb8da87e3b6500d1e5adf2) |
