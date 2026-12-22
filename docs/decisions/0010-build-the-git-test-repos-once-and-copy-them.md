---
type: record
status: active
created: 2026-12-22
---

# Build the git test repos once per session and copy them per test

This is the plan for BW-82, written before the change it names, as the backlog's Decide before measuring rule asks. It changes no code.

## Status

Accepted

## Context

On Windows the core unit suite is slow, and every commit hook, push hook and mutation proof pays for it.

**The measurement.** One run on Windows on 2026-12-22, at the head of `main`, with `mise exec -- uv run python -m pytest core/tests --durations=0 -q`:

- 566 passed, 2 skipped. Pytest reported 113.85 s, and the shell clock read 118.9 s. The 2026-11-29 run took 160 to 183 s on the same kind of machine. The log is kept outside the repo.
- `core/tests/test_code_state.py` takes 107.15 s of the 109.91 s that `--durations=0` lists, which is 97%. Its 33 tests use `git` through a helper that starts one `git` process per call. Every other test file together takes under 3 s.

**Where the 107 s goes.**

| Cost | Tests | Seconds | Per test |
|---|---|---|---|
| The `repo` fixture: `git init`, `git config`, `git add`, `git commit` | 16 | 37.6 | 1.7 to 3.2, mean 2.3 |
| The seven tests that build a submodule pair with `make_submodule_repo`, setup and call | 7 | 42.6 | about 6 |
| The other calls in the file | 18 | 27.0 | 1.5 |

The three rows add up to the 107 s. One more test, `test_a_foreign_index_does_not_hide_a_registered_submodule` (about 4.8 s), builds a submodule repo too and sits in the third row. `test_the_callers_git_variables_never_change_what_is_captured` also takes about 4.8 s there, but on its own 19 `git` calls, not on a submodule build.

**The cause.** Each test builds its repo from nothing, every time. The `repo` fixture makes 4 `git` calls (`init`, `config`, `add`, `commit`), and `make_submodule_repo` makes 6 (an inner repo with `init`, `add`, `commit`, then a top repo with `init`, `submodule add`, `commit`). On Windows the fixture costs 2.3 s over 4 calls, about 0.58 s a call. The third row costs 27.0 s over 171 calls, about 0.16 s a call, so a call costs more when it creates a repo than when it reads one. The code under test is not slow.

Nothing was timed below the test level. A single `git init` and a single `git submodule add` were not timed alone, so the per-call times above are quotients, not direct readings.

## Decision

Build each repo shape once per test session and copy the folder for each test.

1. A session-scoped fixture builds the plain repo (the current `repo` contents) once in a folder from `tmp_path_factory`.
2. `make_submodule_repo` is a plain function that eight tests call as `make_submodule_repo(tmp_path)`, so it cannot ask for a fixture. The one mechanism is a module-level cache keyed by the submodule's name, plus an autouse session fixture that hands the cache its `tmp_path_factory` folder. The first call for a name builds the pair in that folder. Every call, the first included, returns a copy. There are two names, `sub` and `my sub`.
3. The function-scoped `repo` fixture copies the plain template into the test's `tmp_path` with `shutil.copytree`. `make_submodule_repo` copies the cached `top` the same way. Every test gets a copy, including the first one to ask for a shape, and neither starts a `git` process after the first build.
4. The tests, their calls to `make_submodule_repo(tmp_path)`, the helper `git()` and the code under test do not change. A test that edits its repo edits its own copy.

**Expected saving, from the measured numbers.**

- Plain repo: 16 builds at 2.3 s become 1 build at about 2.3 s plus 16 copies. A copy of a repo with three small files is a few dozen small file writes, taken here as at most 0.2 s on Windows, which is a guess to be checked by the run. Saving: 37.6 - (2.3 + 16 x 0.2) = about 32 s.
- Submodule pair: eight tests call `make_submodule_repo`, and two names mean 2 builds and 8 copies of `top` at 0.4 s. The seven submodule-only tests cost 42.6 s, about 6 s each, and `test_a_foreign_index_does_not_hide_a_registered_submodule` costs about 4.8 s. If those times were all setup, the saving would be 42.6 - (2 x 6 + 7 x 0.4) = about 28 s for the seven and 4.8 - 0.4 = about 4 s for the eighth. That is an upper bound, because each test still runs its own `git` calls after the copy.
- Total saving: at most about 64 s, so the suite lands at about 50 s at best. The seven tests' own 36 `git` calls, at about 0.16 s each, add about 6 s, which puts it nearer 55 s against the 60 s target. The margin is 5 to 10 s.

If the copy costs 0.5 s instead of 0.2 s, the saving falls by about 10 s (16 x 0.3 plus 8 x 0.6) and the suite lands between 60 and 65 s, over the target. So the target may need a second step, planned from the new `--durations=0` listing. The run decides.

## Risks

- **Isolation.** A copy must not share state with the template or with another test. `copytree` copies the files, so edits stay in the copy. The template folder is never handed to a test, and a test never runs `git` in it.
- **Absolute paths inside a copied submodule pair.** `git submodule add` writes the inner repo's absolute path into `.gitmodules` and `.git/config` of `top`. A copy of `top` still names the template's `inner`. The code under test reads the tree and the submodule's own status and never fetches, so this should not matter. If a test shows it does, the fix is to copy `inner` and `top` together and rewrite the URL with one `git config` call, a few processes at most.
- **Git's own paths.** The submodule's `.git` file points at `../.git/modules/<name>`, relative. A copy keeps that link. If a git version writes an absolute path there, the copy breaks, and the test fails loudly, not silently.
- **Windows file locks and read-only files.** Git writes its object files read-only on Windows. `copytree` copies them as they are, and pytest's own `tmp_path` cleanup already removes such folders. The session folder is removed by pytest at the end of the session.
- **Line endings.** The `repo` fixture sets `core.autocrlf` false so the files stay as written. The copy keeps the bytes and that setting.
- **Weaker tests.** The tests would run the same assertions on the same repo contents. They would no longer exercise `git init` and `git commit` each time, and nothing in the file asserts on those commands. No assertion, test or mutation scope is removed.

## Rejected

- **Run the tests in parallel with `pytest-xdist`.** It adds a dependency and a second moving part. It cuts wall time but not the work, and the mutation proofs already run four workers at once, so they would compete.
- **Fake `git`.** The tests check what `capture_code_state` does against real `git` output. A fake would test the fake.
- **Skip the slow tests on Windows.** It hides the cost and weakens the gate where it runs most.

## Measuring

The plan merges first. Then the change, and one run from its checkout on the same Windows machine, with nothing else heavy running:

```sh
mise exec -- uv run python -m pytest core/tests --durations=0 -q
```

- **Success:** the whole run finishes in under 60 s, 566 tests pass and 2 are skipped, as before, and `pre-commit run --all-files --hook-stage pre-push` passes.
- **Close:** between 60 and 75 s, which the estimate above makes a real possibility. Keep the change, and plan a second step from the new `--durations=0` listing, which would name what is left (the 18 other calls, 27 s now).
- **Failure:** a test fails only because it shares state with another. Fix the sharing, not the test.

The change touches no file under `src/`, so `AGENTS.md` asks for no mutation numbers. Its PR instead shows that handing a test the template itself, in place of a copy, makes existing tests fail, once for the plain repo and once for the submodule pair.

## Choices

- 2026-12-22. Decision: Build each repo shape once per session and copy it per test, and leave the tests and the code under test as they are. Data: a 2026-12-22 Windows run of `core/tests` read 113.85 s, and `test_code_state.py` took 107.15 s of it, split into 37.6 s of the `repo` fixture over 16 tests and 42.6 s of seven submodule tests. Cost accepted: the fixtures get a session-scoped layer and a module-level cache keyed by name, and the copy may share absolute paths with its template. Revisit: when the timing run reads 60 s or more.
- 2026-12-22. Dial (calibrate, then fix): the copy cost = 0.2 s per repo. Lives: the saving estimate in this record. Moves on: the `--durations=0` listing of the first run after the change. Adjusted by: the agent that writes the change. Fixes when: the first run after the change.
- 2026-12-22. Deferred: a direct timing of one `git init` and one `git submodule add` on this machine. Reopens: if the timing run reads over 60 s, since the per-call times are quotients and not a reading. Collect: the time of each `git` process, from one run with a wrapper that logs it.

## Out of scope

The hook config, the CI workflow, the code under test, other test files, and the integration suite.

## Consequences

`core/tests/test_code_state.py` gets two session-scoped fixtures and a copy step. No source file changes. The 2026-11-29 figure of 183 s stays in the backlog row until the change lands.
