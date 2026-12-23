---
type: record
status: active
created: 2026-12-22
---

# The agent merges a change that weakens a check, once its reason and evidence are on record

## Status

Accepted. Supersedes [decision 0005](0005-the-agent-merges-on-recorded-evidence.md).

## Context

Decision 0005 let the agent merge on recorded evidence, but sent two kinds of change to a person: one that weakens a check, and one that changes the merge rule.

- The text and the practice did not match. An agent merged [#81](https://github.com/kphutt/bulwark/pull/81), [#82](https://github.com/kphutt/bulwark/pull/82) and [#83](https://github.com/kphutt/bulwark/pull/83), which made changes of those kinds.
- The maintainer works alone. [#113](https://github.com/kphutt/bulwark/pull/113) had passed its review and its checks, and still waited for a person, and other pull requests waited behind it.
- The maintainer's other projects already let the agent merge such a change on written evidence. On 2026-12-22 the maintainer chose the same rule for this repo.

## Decision

The agent may merge a change that weakens, removes, skips or narrows a check, or that changes a merge or review rule, when all of these hold:

- The pull request's body says what gets weaker.
- The body gives the reason with its evidence, as a dated Decision or Dial line. A choice put off for later does not merge.
- The automated review is clean on the final head, and the body already said both when that review ran.

The rest of decision 0005 stays:

- The review is clean on the final head, every thread is resolved and the required checks pass.
- The agent posts a "Merge record" comment, with a source for each line, just before the merge. If a line can't be filled in, the agent doesn't merge.
- A gate path also needs a separate security review with no high or medium findings, and a line in the body saying whether the change strengthens, is neutral to, or weakens the checks.
- GitHub's auto-merge setting is never turned on.

Some actions need the maintainer's yes first, whoever merges. `AGENTS.md` now lists them.

## Rejected

- **Keep decision 0005.** A second pair of eyes always looks at a weakened check. But every such change waits for the one maintainer, and the rule had already been passed over three times.
- **Let the agent merge a weakening change like any other.** A weakened check could then land without anyone saying so.

## Consequences

- No person has to look before a weakened check reaches `main`. Decision 0005 warned that a gate cannot judge a change to itself, and that is still true. What stands in its place is the automated review, which reads the stated reason against the change, and a written record the maintainer can check afterwards and revert.
- `AGENTS.md`, "Who merges a pull request", states the rule. `.github/CODEOWNERS` points to it.
- Look at this again if a weakened check lands whose body did not say so, or if a check weakened this way lets a defect through.
- To change this rule, write a new record that supersedes this one. A change that drops or loosens a proof, or narrows the list of actions that need the maintainer's yes, needs that yes too.
