---
type: record
status: active
created: 2026-12-22
---

# Build the Mindustry plugin with Gradle

## Status

Accepted

## Context

The Mindustry pack has a small Java plugin, and something has to compile it against the game's code and pack it into a jar. The repo has used Gradle, a common Java build tool, since the first plugin, but no record said why.

Mindustry itself builds with Gradle. So does the Java mod template that the game's author publishes. On 2026-12-22 both [Anuken/Mindustry at 40da004](https://github.com/Anuken/Mindustry/tree/40da0047a1b78bd11d384ca5ea82e5722b84e0b5) and [Anuken/MindustryJavaModTemplate at 32898e9](https://github.com/Anuken/MindustryJavaModTemplate/tree/32898e9270bf986337388353b5ba6fe2f9c1b95b) had a Gradle build file and the Gradle wrapper, a small script that fetches one set version of Gradle.

## Decision

Keep Gradle, run through the wrapper in `games/mindustry/plugin/`, because it is the standard for the game.

The wrapper pins the Gradle version and the SHA-256 of its download. A version bump of Gradle does not need a new decision.

## Rejected

- **Java's own `javac` and `jar` tools.** One less tool to download and keep current, and the launcher already fetches the pinned server jar and checks it, so `javac` has something to compile against. In review, the plugin compiled and packed this way. The jar was not loaded in a server. But we would write and look after our own build script, where Gradle is what people who build Mindustry already use.

## Choices

- 2026-12-22. Decision: the Mindustry plugin builds with Gradle. Data: the game and its author's Java mod template both build with Gradle, read at the two commits above. Cost accepted: one more tool to download and keep current. Revisit: if Mindustry moves to another build tool.

## Consequences

Nothing in the build changes. Someone who has built Mindustry or a mod from the author's template will know the tool. A new pack picks its own build tool, since this record covers only the Mindustry plugin.
