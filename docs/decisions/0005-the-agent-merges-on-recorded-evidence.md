---
type: record
status: superseded
created: 2026-11-28
---

# The agent merges on recorded evidence, and a person merges any weakening change

## Status

Superseded by [decision 0013](0013-the-agent-merges-a-weakening-change-on-evidence.md) on 2026-12-22. A person no longer has to merge a change that weakens a check or changes the merge rule. The text below is the rule as it stood before then.

## Context

Every change lands through a reviewed pull request. The question is who merges it. Some paths run code without a person starting it, or change which checks run: `.github/`, `.pre-commit-config.yaml` and `.gitleaks.toml`, plus the other paths in `.github/CODEOWNERS`.

Two facts shape the answer.

- A gate cannot judge a change to itself. A commit that disables a hook or drops a check still passes CI, because CI runs the checks that commit left in place.
- The maintainer wants each merge approved with data, not by a glance at a green build.

## Decision

The agent merges a pull request on recorded evidence. Gate paths also need a security review, and a person merges any change that weakens a check or changes this rule.

- The agent may merge with `gh merge-safe`, including a pull request that touches CODEOWNERS paths, once the automated review is clean on the final head commit, every review thread is resolved and the required checks pass on that head. GitHub's auto-merge setting is never turned on.
- Just before the merge, the agent posts a "Merge record" comment. Every line is one line long and comes from a source. If a line can't be filled in, the agent doesn't merge.
- A pull request that touches a gate path also needs a separate security review with no high or medium findings, and its body says whether the change strengthens, is neutral to, or weakens the checks.
- A change that weakens, removes or skips a check is always merged by a person. So is any change to the merge rule itself.

## Rejected

- **A person merges every CODEOWNERS pull request.** It is the simplest rule, but it puts a person in the way of changes that carry no risk to the checks, and it records no evidence of why a merge was safe.
- **The agent merges everything, weakening changes included.** The gate cannot judge a change to itself, so nothing independent would stand between a weakened check and `main`.

## Consequences

- AGENTS.md "Who merges a pull request" states the rule. `.github/CODEOWNERS` records ownership and names the gate paths.
- Branch protection requires a pull request and the strict `verify` check. A required path guard for the gate paths is backlog item BW-2.
- To change this rule, write a new record that supersedes this one. Under this record a person merged it; decision 0013 replaces that.
