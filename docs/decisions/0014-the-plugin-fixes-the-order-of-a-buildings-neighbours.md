---
type: record
status: active
created: 2026-12-22
---

# The plugin fixes the order of a building's neighbours by putting its own iterators in two sets

## Status

Accepted

## Context

A run with drills that feed belts did not match its own replay. In Mindustry v160.8, a drill or a router takes turns through its list of neighbours, and the game builds that list from a set that iterates by the JVM's identity hash, which differs from run to run. A second set of the same kind orders the updates around a changed tile. The bridge doc's [fourth finding](../design/mindustry-bridge.md#a-fourth-finding-the-order-of-a-buildings-neighbours) has the cause and the measurements.

The two sets are `Building.tmpTiles` and `Tile.tileSet`. Both are plain Arc `ObjectSet`s in `static final` fields. A fix has to reach inside the game or the JVM somewhere, so the question was which way depends least on private code and still works. It was settled by measurement.

## The options

- **A. Replace both sets** with Arc's `OrderedSet`, which iterates in the order entries were added. Java refuses to write a `static final` field by reflection, so this uses `sun.misc.Unsafe`.
- **B. Sort each list after the game fills it**, from Mindustry's public events.
- **C. Change the JVM's identity hash** with the flag `-XX:hashCode`. Value 2 gives every object the same hash. Value 3 counts up from one object to the next.
- **D. Keep both sets, and replace their iterators.** An `ObjectSet` keeps two iterators in private fields that are not `final`, and hands them out in turn. The plugin puts two of its own there, by plain reflection, which go through the same buildings by position.

## The tests

The tests, the pass rule and the ranking were written down on 2026-12-22, before B, C or D had run. "Main" is the plugin with no fix.

1. The replay test, `test_belts_integration.py`, 10 times. Each time replays one run three ways, so 30 replays.
2. Runs that already repeated must stay the same as on main: the scripted agent on Maze at seed 0, and the repeat check's seeds 1, 2 and 3 on Fork.
3. A sandbox layout with belts, routers, larger blocks, liquids and power is built, partly removed, rebuilt, given to another team and given back. This is played 5 times on one server and 3 on another. Each building's neighbours, each power graph's order, the stored power and what each building holds must be the same in all 8 plays. Which buildings are neighbours must match main's first play.
4. Speed, for information only.

An option passes if it passes tests 1, 2 and 3 in full. Of those that pass, the one that depends least on private code wins, with what Java allows weighed first. The ranking was B, then D, then C, then A. B uses only public calls. D uses four fields of the game and its library, three of them private. C uses no private field, but the flag is experimental, the JVM's own source calls it "(Unstable)", and only a server that our launcher starts has it. A uses two fields, one of them private, and calls that Java plans to remove.

The first try at test 3 crashed for every option, main included, because the test script sent a `place` before it had read an observation. The script was corrected and test 3 run again for main and the options that had passed test 1. B and C with value 3 had already failed test 1, so they were not run again.

## The results

| Option | 1. Replays that matched | 2. Old runs same as main | 3. Plays that differ from the first, of 7 | 4. Ticks per second, scripted Maze, then idle Fork | Passes |
|---|---|---|---|---|---|
| Main, no fix | 1 of 30 | | 7 | 7,314, 77,375 | No |
| A, replace the sets | 30 of 30 | Yes | 0 | 8,006, 37,261 | Yes |
| B, sort from events | 16 of 30 | Yes | Not run | 7,819, 78,600 | No |
| C, value 2 | 30 of 30 | Yes | 0 | 9,090, 82,670 | Yes |
| C, value 3 | 1 of 27 | Yes | Not run | 9,133, 85,516 | No |
| D, replace the iterators | 30 of 30 | Yes | 0 | 9,267, 76,925 | Yes |

- C with value 2 lost its tenth try to a failed build of the plugin, before any replay, so an eleventh was run in its place. Value 3 lost its last try the same way. It had already failed, so it was not made up.
- On main, the plays of test 3 differed in the order of neighbours and the order of power graphs from the first look on. After buildings were removed, they also differed in stored power, and in which buildings were neighbours.
- The speeds come from one server each, with other work on the machine, so a gap between two rows says little. Nothing in them points to a cost for D.

## Decision

D. When the plugin starts, its `Proximity` class puts its own iterators in both sets. They go through the buildings by position: west to east, then south to north. If one of the four fields is missing or has another type, or a set does not use the new iterators, every reset is refused, so no run starts that might not repeat. `test_proximity_refusal_integration.py` checks each case on a copy of the plugin with one line changed.

The version that ships is the one tested as D, plus those checks. It passed the replay test 10 times out of 10, and the old runs of test 2 were the same as on main.

All of this ran on Mindustry v160.8 with Eclipse Temurin JDK 17.0.21+9, on one Windows machine.

## Rejected

- **A.** It passes, but Java plans to remove the calls it needs. [JDK 23](https://github.com/openjdk/jdk/blob/jdk-23-ga/src/jdk.unsupported/share/classes/sun/misc/Unsafe.java) marks them for removal, and [JDK 24](https://github.com/openjdk/jdk/blob/jdk-24-ga/src/jdk.unsupported/share/classes/sun/misc/Unsafe.java) and later warn on the first use. No release is named for the removal.
- **B.** It fails. The game tells buildings of a new neighbour, and joins their power graphs, before it raises any event, so blocks can act on the unsorted list first.
- **C with value 2.** It passes, and it needs no private field. But the flag is [marked experimental and "(Unstable)"](https://github.com/openjdk/jdk/blob/jdk-17-ga/src/hotspot/share/runtime/globals.hpp), and the JVM refuses to start with it unless a second flag unlocks experimental options. It changes the hash of every object in the server. It also helps only servers that our launcher starts. The plugin could refuse to run without it, by checking that two new objects have the same identity hash.
- **C with value 3.** It fails. The count depends on every object hashed before, on any thread, so a used server and a fresh one differ.
- **Leave the game alone, and say that runs with belts may not replay.** A replay is how a run's log is checked, and drills that feed belts are ordinary play.

## Consequences

- The plugin changes the order in which Mindustry handles neighbouring buildings. The sets hold the same buildings, so no rule changes, but a run with drills and belts can differ from one recorded before.
- D still depends on the game's internals: two fields of Mindustry and two of Arc, three of them private. A new version of either can break it. A reset then says why, and the plugin needs a new fix.
- A longer run of 8 waves, recorded on three fresh servers, matched all 6 of its replays. Recorded after a game that was reset before its next tick, it matched 0 of 6. That has another cause, a list of waiting physics bodies that no reset cleared, and this decision does not fix it. A later change does: a reset now clears that list. The [bridge doc](../design/mindustry-bridge.md#a-fourth-finding-the-order-of-a-buildings-neighbours) has the measurements.
- Nothing here ran on a JDK newer than 17. D writes no `final` field and calls nothing that JDK 17 marks as deprecated.
- Look at this again when the pinned Mindustry version or the pinned JDK changes.
