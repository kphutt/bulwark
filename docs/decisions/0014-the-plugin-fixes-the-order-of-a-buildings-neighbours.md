---
type: record
status: active
created: 2026-12-22
---

# The plugin fixes the order of a building's neighbours by replacing two sets

## Status

Proposed.

## Context

A run with drills that feed belts did not match its own replay. In Mindustry v160.8, a drill or a router takes turns through its list of neighbours, and the game builds that list from a set that iterates by the JVM's identity hash, which differs from run to run. A second set of the same kind orders the updates around a changed tile. The bridge doc's [fourth finding](../design/mindustry-bridge.md#a-fourth-finding-the-order-of-a-buildings-neighbours) has the cause and the measurements.

The two sets are `Building.tmpTiles` and `Tile.tileSet`. Both are `static final` fields.

## Decision

When the plugin starts, its `Proximity` class replaces both sets with an `OrderedSet`, Arc's own set that iterates in the order entries were added. It writes the fields with three methods of `sun.misc.Unsafe`: `staticFieldBase`, `staticFieldOffset` and `putObjectVolatile`. If a field is missing or holds something else, or the write fails, every reset is refused, so no run starts that might not repeat.

This was tested on Mindustry v160.8 with Eclipse Temurin JDK 17.0.21+9, on one Windows machine.

## How long Java allows it

Read on 2026-12-22 from each release's own source of `sun.misc.Unsafe` in the OpenJDK repository:

| JDK | What happens to these three calls | Source |
|---|---|---|
| 17, the pinned one | Allowed, and not deprecated | [jdk-17-ga](https://github.com/openjdk/jdk/blob/jdk-17-ga/src/jdk.unsupported/share/classes/sun/misc/Unsafe.java) |
| 18 to 22 | Allowed. `staticFieldBase` and `staticFieldOffset` are deprecated since 18 | [jdk-18-ga](https://github.com/openjdk/jdk/blob/jdk-18-ga/src/jdk.unsupported/share/classes/sun/misc/Unsafe.java) |
| 23 | Allowed. All three are deprecated for removal | [jdk-23-ga](https://github.com/openjdk/jdk/blob/jdk-23-ga/src/jdk.unsupported/share/classes/sun/misc/Unsafe.java) |
| 24, 25 and 26 | Allowed, with a warning on the first call | [jdk-24-ga](https://github.com/openjdk/jdk/blob/jdk-24-ga/src/jdk.unsupported/share/classes/sun/misc/Unsafe.java), [jdk-26-ga](https://github.com/openjdk/jdk/blob/jdk-26-ga/src/jdk.unsupported/share/classes/sun/misc/Unsafe.java) |
| A release not yet named | Removed. The warning in 24 and later says so, with no release number | The same files |

The development branch, for JDK 29 on that day, still only warns. The deprecation and the warning come from [JEP 471](https://openjdk.org/jeps/471) and [JEP 498](https://openjdk.org/jeps/498), which may name later steps. Those two pages were not read for this record, because the site refused automated requests. So the known end is a removal with no release number yet, and JDK 24 is the first version that says so when the plugin runs. The bridge doc's measurements hold for the pinned JDK 17 only.

## Rejected

- **Sort each building's list after the game builds it.** It needs no write to a `static final` field. But `updateProximity` tells the building and its neighbours of the change before it returns, so a block could act on the unsorted list first, and the plugin would need a hook after every update. That comes from reading the game's bytecode. It was not built or measured.
- **Leave the game alone, and say in the README that runs with belts may not replay.** Nothing could break with a new Java version. But a replay is how a run's log is checked, and drills that feed belts are ordinary play.
- **Write the fields by plain reflection.** Java refuses to write a `static final` field that way. This was not tried here.

## Consequences

- The plugin changes the order in which Mindustry handles neighbouring buildings. The sets hold the same buildings, so no rule should change, but a run with drills and belts can differ from one recorded before.
- Moving to a JDK that refuses these calls stops every reset, with a message that says why. The plugin then needs another way, or that JDK needs a flag that allows the calls.
- Look at this again when the pinned Mindustry version or the pinned JDK changes.
