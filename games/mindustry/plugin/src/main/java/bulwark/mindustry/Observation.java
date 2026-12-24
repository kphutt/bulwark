package bulwark.mindustry;

import arc.func.Floatc2;
import arc.math.Mathf;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import mindustry.Vars;
import mindustry.ai.WaveSpawner;
import mindustry.content.StatusEffects;
import mindustry.game.SpawnGroup;
import mindustry.game.Team;
import mindustry.gen.Building;
import mindustry.gen.Groups;
import mindustry.gen.Unit;
import mindustry.world.Tile;
import mindustry.world.blocks.storage.CoreBlock.CoreBuild;

/**
 * The {@code observe} reply: the game's state as JSON-ready maps and lists. Its section in
 * games/mindustry/protocol.md gives the shape, and where in Mindustry v160.8 each value comes from.
 *
 * <p>The reply is deterministic: the same game state always gives the same bytes, except for the
 * {@code episode}, which counts map loads on the server. Every object's members come in a fixed
 * order, the items come in the game's item order, the buildings come
 * sorted by tile, row by row, the units come sorted by position and then by every other field, and
 * each coming wave's enemies come sorted by type and team. Nothing here depends on the order
 * Mindustry happens to keep its entities in, or on the order the map's wave rules list them in.
 *
 * <p>It reads game state, so call it on the game thread only.
 */
final class Observation {

    /** The order of the buildings list: by row from the bottom, then by column from the left. */
    static final Comparator<Building> TILE_ORDER =
            Comparator.comparingInt(Building::tileY).thenComparingInt(Building::tileX);

    /**
     * How many waves the coming list holds, starting with the one the countdown runs to. It is the
     * lookahead the game's own HUD uses to warn of a guardian wave, in {@code HudFragment.build}.
     */
    static final int COMING_WAVES = 10;

    /**
     * The order of the units list: by position, row by row like the buildings, then by type, team
     * and health. Two units that tie on all of these write the same text, so their order in the
     * list cannot change the reply's bytes.
     */
    static final Comparator<Unit> UNIT_ORDER = Comparator.comparingDouble((Unit unit) -> unit.y)
            .thenComparingDouble(unit -> unit.x)
            .thenComparing(unit -> unit.type.name)
            .thenComparing(unit -> unit.team.name)
            .thenComparingDouble(unit -> unit.health);

    private Observation() {}

    /**
     * The observation of the loaded map.
     *
     * @throws Methods.CallError if no map is loaded
     */
    static Map<String, Object> read() throws Methods.CallError {
        return read(false);
    }

    /**
     * The observation of the loaded map, with the {@code ground} member before {@code episode} when
     * {@code withGround} is set.
     *
     * @throws Methods.CallError if no map is loaded
     */
    static Map<String, Object> read(boolean withGround) throws Methods.CallError {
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
        result.put("units", units());
        if (withGround) {
            result.put("ground", Ground.read());
        }
        result.put("episode", Episode.current());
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
        wave.put("coming", comingWaves());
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

    /**
     * Every building on the map, read from the map's tiles. A building covers each tile of its
     * block, and {@code Tile.build} points to it from all of them, so it is listed once: from the
     * tile it sits on, its {@code Building.tile}, the one that {@code Tile.isCenter()} picks.
     *
     * <p>It does not read {@code Groups.build}. {@code Tile.changeBuild} adds a building there only
     * when its block updates, so a wall is never in it, and {@code BuildingComp.sleep} takes a
     * building out of it once it has had nothing to do for 60 ticks, such as an empty conveyor.
     *
     * <p>{@code Tiles} keeps its tiles row by row, so the scan already finds them in tile order.
     * The sort keeps that order if a Mindustry version stores them another way.
     */
    private static List<Object> buildings() {
        List<Building> all = new ArrayList<>();
        for (Tile tile : Vars.world.tiles) {
            Building build = tile.build;
            if (build != null && build.tile == tile) {
                all.add(build);
            }
        }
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

    private static List<Object> units() {
        List<Unit> all = new ArrayList<>(Groups.unit.size());
        Groups.unit.each(all::add);
        all.sort(UNIT_ORDER);
        List<Object> out = new ArrayList<>(all.size());
        for (Unit unit : all) {
            Map<String, Object> entry = new LinkedHashMap<>();
            entry.put("type", unit.type.name);
            // World units over tilesize, which is 8, a power of two, so the tile position is exact.
            entry.put("x", unit.x / Vars.tilesize);
            entry.put("y", unit.y / Vars.tilesize);
            entry.put("health", unit.health);
            entry.put("team", unit.team.name);
            out.add(entry);
        }
        return out;
    }

    /**
     * The next {@link #COMING_WAVES} waves, as {@code Logic.runWave} would spawn them now. The
     * first is the wave the countdown runs to, whose number is {@code GameState.wave}.
     */
    private static List<Object> comingWaves() {
        List<SpawnGroup> groups = new ArrayList<>();
        List<Long> spawnPoints = new ArrayList<>();
        for (SpawnGroup group : Vars.state.rules.spawns) {
            // WaveSpawner.spawnEnemies skips a group with no type.
            if (group.type == null) {
                continue;
            }
            groups.add(group);
            spawnPoints.add(spawnPoints(group));
        }
        List<Object> out = new ArrayList<>(COMING_WAVES);
        for (int k = 0; k < COMING_WAVES; k++) {
            long number = (long) Vars.state.wave + k;
            // Type name, then team name, then the count. Both maps sort by name.
            Map<String, Map<String, Long>> counts = new TreeMap<>();
            for (int g = 0; g < groups.size(); g++) {
                SpawnGroup group = groups.get(g);
                long count = spawnedPerPoint(group, number) * spawnPoints.get(g);
                if (count == 0) {
                    continue;
                }
                // WaveSpawner.spawnUnit gives a group with no team the rules' wave team.
                Team team = group.team == null ? Vars.state.rules.waveTeam : group.team;
                counts.computeIfAbsent(group.type.name, name -> new TreeMap<>())
                        .merge(team.name, count, Long::sum);
            }
            List<Object> enemies = new ArrayList<>();
            counts.forEach((type, teams) -> teams.forEach((team, count) -> {
                Map<String, Object> enemy = new LinkedHashMap<>();
                enemy.put("type", type);
                enemy.put("team", team);
                enemy.put("count", count);
                enemies.add(enemy);
            }));
            Map<String, Object> wave = new LinkedHashMap<>();
            wave.put("number", number);
            wave.put("enemies", enemies);
            out.add(wave);
        }
        return out;
    }

    /**
     * The units one spawn point gets from a group in the wave with this number, as
     * {@code WaveSpawner.spawnEnemies} works it out: {@code SpawnGroup.getSpawned} of the number
     * less 1, scaled by the campaign's difficulty on a campaign sector.
     */
    private static long spawnedPerPoint(SpawnGroup group, long number) {
        long index = number - 1;
        // A group ends at SpawnGroup.never, Integer.MAX_VALUE, at the latest, so no group spawns
        // in a wave past it. The game's own int wave counter would overflow first.
        if (index > Integer.MAX_VALUE) {
            return 0;
        }
        int spawned = group.getSpawned((int) index);
        if (spawned == 0) {
            return 0;
        }
        if (Vars.state.isCampaign()) {
            float multiplier = Vars.state.getPlanet().campaignRules.difficulty.enemySpawnMultiplier;
            spawned = Math.max(1, group.effect == StatusEffects.boss
                    ? (int) (spawned * multiplier)
                    : Mathf.round(spawned * multiplier));
        }
        return spawned;
    }

    /**
     * The number of places a group spawns at in a wave. {@code WaveSpawner.spawnEnemies} spawns a
     * group's units once at every place that its private {@code eachFlyerSpawn} or
     * {@code eachGroundSpawn} gives for the group's spawn filter: the map's spawn tiles, and in
     * attack mode the wave team's cores. The plugin counts them by calling those same two methods,
     * so the count follows every rule they apply, such as skipping a walled-in core for ground
     * units, with no copy of those rules here.
     */
    private static long spawnPoints(SpawnGroup group) {
        long[] count = {0};
        try {
            if (group.type.flying) {
                Floatc2 counter = (x, y) -> count[0]++;
                SpawnMethods.EACH_FLYER_SPAWN.invoke(Vars.spawner, group.spawn, counter);
            } else {
                Object counter = Proxy.newProxyInstance(
                        WaveSpawner.class.getClassLoader(),
                        new Class<?>[] {SpawnMethods.SPAWN_CONSUMER},
                        (proxy, method, args) -> {
                            if (method.getDeclaringClass() == Object.class) {
                                return switch (method.getName()) {
                                    case "hashCode" -> System.identityHashCode(proxy);
                                    case "equals" -> proxy == args[0];
                                    default -> "spawn counter";
                                };
                            }
                            count[0]++;
                            return null;
                        });
                SpawnMethods.EACH_GROUND_SPAWN.invoke(Vars.spawner, group.spawn, counter);
            }
        } catch (IllegalAccessException error) {
            throw new IllegalStateException("cannot call WaveSpawner's spawn methods", error);
        } catch (InvocationTargetException error) {
            Throwable cause = error.getCause();
            if (cause instanceof RuntimeException runtime) {
                throw runtime;
            }
            if (cause instanceof Error fatal) {
                throw fatal;
            }
            throw new IllegalStateException("WaveSpawner's spawn method failed", cause);
        }
        return count[0];
    }

    /**
     * WaveSpawner's two private spawn walks, found the first time a wave is counted. If a
     * Mindustry version renames them, that observe fails with a LinkageError, which the bridge
     * sends back as an internal error reply.
     */
    private static final class SpawnMethods {
        static final Class<?> SPAWN_CONSUMER;
        static final Method EACH_GROUND_SPAWN;
        static final Method EACH_FLYER_SPAWN;

        static {
            try {
                SPAWN_CONSUMER = Class.forName(
                        "mindustry.ai.WaveSpawner$SpawnConsumer", false, WaveSpawner.class.getClassLoader());
                EACH_GROUND_SPAWN = WaveSpawner.class.getDeclaredMethod(
                        "eachGroundSpawn", int.class, SPAWN_CONSUMER);
                EACH_FLYER_SPAWN = WaveSpawner.class.getDeclaredMethod(
                        "eachFlyerSpawn", int.class, Floatc2.class);
                EACH_GROUND_SPAWN.setAccessible(true);
                EACH_FLYER_SPAWN.setAccessible(true);
            } catch (ReflectiveOperationException error) {
                throw new LinkageError("WaveSpawner's spawn methods are not as in Mindustry v160.8", error);
            }
        }

        private SpawnMethods() {}
    }
}
