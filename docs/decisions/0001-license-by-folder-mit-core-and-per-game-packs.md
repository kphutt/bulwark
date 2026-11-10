---
type: record
status: active
created: 2026-11-10
---

# License by folder: an MIT core, and each game pack as its game requires

## Status

Accepted

## Context

bulwark has a game-agnostic core and one pack per game ([decision 0002](0002-build-a-generic-core-with-per-game-packs.md)). The first pack is for Mindustry. Later packs may target games under several different licences.

How a pack reaches its game decides what licence the pack can carry. The GPL FAQ draws the line by how two pieces of code communicate.

- Code linked into a program, making function calls and sharing data structures, forms one combined program with it. If that program is GPL, the linked code must be under the GPL or a GPL-compatible licence.
- Pipes, sockets and command-line arguments are normally used between separate programs. A program that talks to a GPL game that way is normally a separate work, and the game's licence sets no terms for it.
- The FAQ adds a limit. Communication intimate enough to exchange complex internal data structures can still make one program.

### The Mindustry pack

Mindustry's `LICENSE` file is the plain GPL-3.0 text, with no added exception for plugins. It states no version limit. Mindustry depends on Anuke's Arc framework, which is under Apache-2.0, and Apache-2.0 is compatible with GPL-3.0.

The Mindustry pack's server plugin is a Java jar that the server loads into its own process. It extends Mindustry's plugin class and calls Mindustry's code directly. That makes it one combined program with Mindustry, so the plugin must be GPL-licensed.

The pack's Python adapter talks to the plugin over a local socket, in JSON messages in the pack's own schema. It does not exchange Mindustry's internal objects. So the adapter and the core are separate programs from Mindustry.

### The core

The core links every pack's adapter, because adapters run in the core's Python process. So its licence must be compatible with every licence a pack might take. A survey read the licence of each game a pack might target, from the game's own licence file.

| Game | Code licence | Source |
|---|---|---|
| Mindustry | GPL-3.0 | <https://github.com/Anuken/Mindustry/blob/master/LICENSE> |
| Shattered Pixel Dungeon | GPL-3.0 | <https://github.com/00-Evan/shattered-pixel-dungeon/blob/master/LICENSE.txt> |
| MicroRTS | GPL-3.0 | <https://github.com/Farama-Foundation/MicroRTS/blob/master/LICENSE> |
| Endless Sky | GPL-3.0 | <https://github.com/endless-sky/endless-sky/blob/master/license.txt> |
| Wesnoth | GPL-2.0-or-later | <https://github.com/wesnoth/wesnoth/blob/master/COPYING> |
| Freeciv | GPL-2.0-or-later | <https://github.com/freeciv/freeciv/blob/main/COPYING> |
| 0 A.D. | GPL-2.0-or-later, art under CC-BY-SA-3.0 | <https://github.com/0ad/0ad/blob/master/LICENSE.txt> |
| OpenTTD | GPL-2.0-only | <https://github.com/OpenTTD/OpenTTD/blob/master/COPYING.md> |
| Lux AI | Apache-2.0 | <https://github.com/Lux-AI-Challenge/Lux-Design-S3/blob/main/LICENSE> |
| Unciv | MPL-2.0 | <https://github.com/yairm210/Unciv/blob/master/LICENSE> |
| Battlecode scaffold | AGPL-3.0 | <https://github.com/battlecode/battlecode25-scaffold/blob/main/LICENSE> |

The survey checked code licences only. Asset licences, such as art, sound and maps, were not checked for most of these games.

Three options were weighed for the core.

### Option A: the whole repo under GPL-3.0

- One licence, and nothing for a contributor to work out.
- Every pack must be GPL-3.0 compatible. A pack for a GPL-2.0-only game, such as OpenTTD, could not link that game's code.
- Nobody could reuse the core in a closed-source project.

### Option B: an Apache-2.0 core

- A permissive licence with an explicit patent grant.
- Apache-2.0 is not compatible with GPL-2.0. A pack linked to a GPL-2.0-only game could not be combined with an Apache-2.0 core.

### Option C: an MIT core

- A permissive licence that is compatible with every licence in the survey, GPL-2.0-only included.
- It has no explicit patent grant.
- The repo carries more than one licence, so each folder's licence must be clear and checked.

## Decision

We license the repo by folder.

- The core, and everything outside a game pack, is under MIT.
- Each game pack is under the licence its game requires. A pack that only talks to its game out of process may carry any licence. A pack with code linked into the game inherits the game's licence.
- The Mindustry pack, everything under `games/mindustry/`, is under GPL-3.0-or-later. Its plugin links Mindustry. Mindustry's licence names no version limit, and GPL-3.0-or-later keeps the pack compatible with Mindustry if Mindustry moves to a later GPL version.

We follow the REUSE standard to keep this exact. `REUSE.toml` sets each folder's licence and copyright. `LICENSES/` holds each licence's full text. The `reuse lint` check runs on every commit.

## Consequences

- The root `LICENSE` file is MIT, so the repo's front page shows the core's licence. The README's licensing section shows which licence covers which folder.
- The core must never import code from a game pack. That rule already holds for design reasons, and it now also keeps GPL code out of the MIT core.
- A pack for a GPL game whose adapter only uses a socket can still be GPL. Mindustry's pack is GPL because its plugin needs to be, and one licence per pack keeps each folder's terms in one place.
- Adding a pack means reading its game's code licence and asset licences before any code lands. The asset check is still open for most games in the survey.
- This is a reading of the licences, not legal advice. The GPL FAQ itself says the line between one program and two is for courts to decide.

## Sources

- GPL FAQ, when a program and its plug-ins are one program: <https://www.gnu.org/licenses/gpl-faq.html#GPLPlugins>
- GPL FAQ, licences for a plug-in to a GPL program: <https://www.gnu.org/licenses/gpl-faq.html#GPLAndPlugins>
- GPL FAQ, separate programs versus one program, including sockets: <https://www.gnu.org/licenses/gpl-faq.html#MereAggregation>
- FSF licence list, Apache-2.0 is compatible with GPL-3.0 and not GPL-2.0: <https://www.gnu.org/licenses/license-list.html#apache2>
- Arc's licence (Apache-2.0): <https://github.com/Anuken/Arc>
- The REUSE specification: <https://reuse.software/spec-3.3/>
