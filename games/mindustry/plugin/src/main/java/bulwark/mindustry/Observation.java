package bulwark.mindustry;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import mindustry.Vars;
import mindustry.game.Team;
import mindustry.gen.Building;
import mindustry.gen.Groups;
import mindustry.world.blocks.storage.CoreBlock.CoreBuild;

/**
 * The {@code observe} reply: the game's state as JSON-ready maps and lists. Its section in
 * games/mindustry/protocol.md gives the shape, and where in Mindustry v160.8 each value comes from.
 *
 * <p>The reply is deterministic: the same game state always gives the same bytes. Every object's
 * members come in a fixed order, the items come in the game's item order, and the buildings come
 * sorted by tile, row by row. Nothing here depends on the order Mindustry happens to keep its
 * entities in.
 *
 * <p>It reads game state, so call it on the game thread only.
 */
final class Observation {

    /** The order of the buildings list: by row from the bottom, then by column from the left. */
    static final Comparator<Building> TILE_ORDER =
            Comparator.comparingInt(Building::tileY).thenComparingInt(Building::tileX);

    private Observation() {}

    /**
     * The observation of the loaded map.
     *
     * @throws Methods.CallError if no map is loaded
     */
    static Map<String, Object> read() throws Methods.CallError {
        if (!Vars.state.isGame()) {
            throw new Methods.CallError(Clock.NO_GAME, "No map is loaded, so there is nothing to observe.");
        }
        Team team = Vars.state.rules.defaultTeam;
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("tick", Clock.wholeTicks(Vars.state.tick));
        result.put("team", team.name);
        result.put("wave", wave());
        CoreBuild core = firstCore(team);
        result.put("core", core == null ? Json.NULL : core(core));
        result.put("buildings", buildings());
        return result;
    }

    /**
     * The team's core lowest in tile order, or null if it has none. Team.core() would give the
     * first in the team's cores list, which is the order the cores were registered in, so it
     * would depend on the map's history rather than its state.
     */
    private static CoreBuild firstCore(Team team) {
        CoreBuild first = null;
        for (CoreBuild core : team.data().cores) {
            if (first == null || TILE_ORDER.compare(core, first) < 0) {
                first = core;
            }
        }
        return first;
    }

    private static Map<String, Object> wave() {
        Map<String, Object> wave = new LinkedHashMap<>();
        wave.put("number", Vars.state.wave);
        wave.put("countdown_ticks", countdownTicks(Vars.state.wavetime));
        wave.put("counting", isCounting());
        return wave;
    }

    /**
     * The wave countdown in whole ticks, rounded up. {@code Logic.update} takes one tick's delta
     * off {@code GameState.wavetime} each tick and runs the wave in the tick that takes it to 0, so
     * this is the number of ticks until the wave runs, while the countdown counts.
     */
    static long countdownTicks(float wavetime) {
        if (!(wavetime > 0f)) {
            return 0L;
        }
        return (long) Math.ceil(wavetime);
    }

    /** Whether Logic.update takes time off the countdown this tick, by the same test it uses. */
    private static boolean isCounting() {
        return Vars.state.rules.waves
                && Vars.state.rules.waveTimer
                && !Vars.state.gameOver
                && !Vars.logic.isWaitingWave();
    }

    private static Map<String, Object> core(CoreBuild core) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("block", core.block.name);
        out.put("x", core.tileX());
        out.put("y", core.tileY());
        out.put("health", core.health);
        // Every core of a team shares one ItemModule, so the first core's items are the team's.
        Map<String, Object> items = new LinkedHashMap<>();
        core.items.each((item, amount) -> items.put(item.name, amount));
        out.put("items", items);
        return out;
    }

    private static List<Object> buildings() {
        List<Building> all = new ArrayList<>(Groups.build.size());
        Groups.build.each(all::add);
        all.sort(TILE_ORDER);
        List<Object> out = new ArrayList<>(all.size());
        for (Building build : all) {
            Map<String, Object> entry = new LinkedHashMap<>();
            entry.put("block", build.block.name);
            entry.put("x", build.tileX());
            entry.put("y", build.tileY());
            entry.put("rotation", build.rotation);
            entry.put("health", build.health);
            entry.put("team", build.team.name);
            out.add(entry);
        }
        return out;
    }
}
