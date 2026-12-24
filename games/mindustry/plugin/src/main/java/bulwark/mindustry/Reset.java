package bulwark.mindustry;

import arc.math.Mathf;
import arc.math.Rand;
import arc.struct.IntFloatMap;
import arc.struct.ObjectMap;
import arc.struct.Seq;
import arc.util.pooling.Pool;
import arc.util.pooling.Pools;
import arc.util.Time;
import java.lang.reflect.Field;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import mindustry.Vars;
import mindustry.async.PhysicsProcess;
import mindustry.entities.EntityGroup;
import mindustry.entities.Lightning;
import mindustry.game.EventType.RulesLoadEvent;
import mindustry.game.Gamemode;
import mindustry.game.Rules;
import mindustry.gen.Groups;
import mindustry.logic.GlobalVars;
import mindustry.maps.MapException;
import mindustry.world.blocks.ConstructBlock;
import mindustry.world.blocks.defense.RegenProjector;

/**
 * The {@code reset} message: load a map by name, seed every random source the plugin can reach,
 * apply the settings, and return the first observation. games/mindustry/protocol.md has the
 * message, and docs/design/mindustry-bridge.md lists the random sources in Mindustry v160.8.
 *
 * <p>Everything here runs on the game thread.
 */
final class Reset {

    /** The largest seed, 2^53 - 1, so a seed reads back the same from JSON in every tool. */
    static final long MAX_SEED = (1L << 53) - 1;

    /** The game modes reset accepts, in the order the protocol lists them. */
    static final List<String> MODES = List.of("survival", "attack", "sandbox");

    /** The mode when the settings name none. */
    static final String DEFAULT_MODE = "survival";

    /** The reset's params, checked. */
    record Params(String map, long seed, String mode, boolean ground) {}

    private Reset() {}

    /** Check a reset's params. It reads no game state, so a refused reset changes nothing. */
    static Params params(Map<String, Object> params) throws Methods.CallError {
        if (params == null) {
            throw invalid("reset needs a map param and a seed param.");
        }
        for (String name : params.keySet()) {
            if (!name.equals("map") && !name.equals("seed") && !name.equals("settings")) {
                throw invalid("reset has an unknown param \"" + Protocol.echo(name) + "\".");
            }
        }
        if (!params.containsKey("map")) {
            throw invalid("reset needs a map param.");
        }
        if (!(params.get("map") instanceof String map) || map.isEmpty()) {
            throw invalid("map must be a map's name, as a non-empty string.");
        }
        if (!params.containsKey("seed")) {
            throw invalid("reset needs a seed param.");
        }
        long seed = seed(params.get("seed"));
        return new Params(map, seed, mode(params.get("settings")), ground(params.get("settings")));
    }

    /** The {@code seed} param: an integer from 0 to {@link #MAX_SEED}. */
    static long seed(Object value) throws Methods.CallError {
        if (!(value instanceof Json.Num number) || !number.isIntegerLiteral()) {
            throw invalid("seed must be an integer.");
        }
        String text = number.text();
        if (text.startsWith("-")) {
            // -0 is still 0. Any other negative number is out of range.
            if (!text.substring(1).chars().allMatch(c -> c == '0')) {
                throw invalid("seed must be at least 0, got " + Protocol.echo(text) + ".");
            }
            return 0;
        }
        // Sixteen digits hold MAX_SEED, which has 16. A longer number is out of range however it reads.
        long seed = text.length() > 16 ? -1 : Long.parseLong(text);
        if (seed < 0 || seed > MAX_SEED) {
            throw invalid("seed must be at most " + MAX_SEED + ", got " + Protocol.echo(text) + ".");
        }
        return seed;
    }

    /** The {@code mode} setting, or {@link #DEFAULT_MODE} when the settings are left out. */
    static String mode(Object settings) throws Methods.CallError {
        if (settings == null) {
            return DEFAULT_MODE;
        }
        if (!(settings instanceof Map<?, ?> map)) {
            throw invalid("settings must be an object.");
        }
        for (Object name : map.keySet()) {
            if (!name.equals("mode") && !name.equals("ground")) {
                throw invalid("settings has an unknown member \"" + Protocol.echo((String) name) + "\".");
            }
        }
        if (!map.containsKey("mode")) {
            return DEFAULT_MODE;
        }
        if (!(map.get("mode") instanceof String mode) || !MODES.contains(mode)) {
            throw invalid("mode must be one of " + String.join(", ", MODES) + ".");
        }
        return mode;
    }

    /**
     * The {@code ground} setting: whether the first observation carries the map's ground. It is
     * false when the settings leave it out.
     */
    static boolean ground(Object settings) throws Methods.CallError {
        if (!(settings instanceof Map<?, ?> map) || !map.containsKey("ground")) {
            return false;
        }
        if (!(map.get("ground") instanceof Boolean ground)) {
            throw invalid("ground must be true or false.");
        }
        return ground;
    }

    /**
     * The map with this name: a built-in map first, then any other map the server has. The name is
     * the map's plain name, with its color tags taken out, matched exactly.
     */
    static mindustry.maps.Map findMap(String name) {
        mindustry.maps.Map builtIn = Vars.maps.defaultMaps().find(m -> m.plainName().equals(name));
        return builtIn != null ? builtIn : Vars.maps.all().find(m -> m.plainName().equals(name));
    }

    /** Run a reset. */
    static Map<String, Object> run(Clock clock, Map<String, Object> raw)
            throws Methods.CallError {
        Params params = params(raw);
        mindustry.maps.Map map = findMap(params.map());
        if (map == null) {
            List<String> names = new ArrayList<>();
            Vars.maps.defaultMaps().each(m -> names.add(m.plainName()));
            throw invalid("The server has no map named \"" + Protocol.echo(params.map())
                    + "\". Its built-in maps are " + String.join(", ", names) + ".");
        }
        Gamemode mode = Gamemode.valueOf(params.mode());
        Rules rules = map.applyRules(mode);
        if (rules.attackMode && !map.teams.contains(rules.waveTeam.id)) {
            throw invalid("The map " + map.plainName() + " has no core of the " + rules.waveTeam.name
                    + " team, so it cannot be played in attack mode.");
        }
        // Look up every field before the old map goes, so a build that lacks one changes nothing.
        Seeds seeds = Seeds.get();
        if (!Pathing.ready()) {
            throw new Methods.CallError(Protocol.INTERNAL_ERROR,
                    "The plugin cannot run this Mindustry build's pathfinder on game time, "
                            + "so it cannot start a repeatable run.");
        }
        if (!Proximity.ready()) {
            throw new Methods.CallError(Protocol.INTERNAL_ERROR,
                    "The plugin cannot give buildings' neighbours a fixed order in this Mindustry "
                            + "build, so it cannot start a repeatable run.");
        }

        Vars.logic.reset();
        seeds.beforeLoad(params.seed());
        try {
            Vars.world.loadMap(map, rules);
        } catch (MapException e) {
            throw invalid("The map " + map.plainName() + " cannot be loaded: " + e.getMessage()
                    + " No map is loaded now.");
        }
        // On a headless server, loadMap logs a failed load and returns without throwing. This is
        // the only sign of it. No test reaches it: a map file the server cannot read never gets
        // into its map list, so a reset can never name one.
        if (Vars.state.map != map) {
            throw new Methods.CallError(Protocol.INTERNAL_ERROR,
                    "The map " + map.plainName() + " failed to load, so no map is loaded now.");
        }
        Vars.state.rules = map.applyRules(mode);
        arc.Events.fire(new RulesLoadEvent(Vars.state.rules));
        Vars.logic.play();
        seeds.afterLoad(params.seed());
        // Logic.play left the game playing. The clock's hold would pause it before the next tick
        // anyway. Pausing it here as well means nothing later in this frame sees it running.
        clock.restart();

        Map<String, Object> settings = new LinkedHashMap<>();
        settings.put("mode", params.mode());
        if (params.ground()) {
            // Left out when false, so a reset that does not ask for it writes the bytes it always did.
            settings.put("ground", true);
        }
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("map", map.plainName());
        result.put("seed", params.seed());
        result.put("settings", settings);
        result.put("observation", Observation.read(params.ground()));
        return result;
    }

    private static Methods.CallError invalid(String message) {
        return new Methods.CallError(Protocol.INVALID_PARAMS, message);
    }

    /**
     * The random sources, counters and lists a reset sets, and the private fields it reaches them
     * by. The bridge doc's Seeding section lists every random source in Mindustry v160.8 and says
     * why each one is or is not here.
     */
    static final class Seeds {
        private static Seeds found;

        /** {@code EntityGroup.lastId}: the next entity id. */
        private final Field entityId;
        /** {@code Lightning.lastSeed}: the seed of the next lightning bolt. */
        private final Field lightningSeed;
        /** {@code PhysicsProcess.physics}: one physics world per collision layer. */
        private final Field physicsWorlds;
        /** {@code PhysicsProcess.PhysicsWorld.rand}: each world's generator for stacked bodies. */
        private final Field physicsRand;
        /** {@code PhysicsProcess.pendingAdds}: new units' bodies, waiting for the next tick. */
        private final Field physicsPending;
        /** {@code RegenProjector.mendMap}: heals by tile, waiting for the next tick. */
        private final Field pendingHeals;
        /**
         * {@code ConstructBlock.lastPlayed}: the wall-clock time of the last build sound. It
         * decides whether a finished build draws from {@code Mathf.rand}. See {@link #beforeLoad}.
         */
        private final Field buildSoundTime;
        /** {@code Groups.freeQueue}: removed pooled entities, returned to their pools next tick. */
        private final Field freeQueue;
        /** {@code Pools.typePools}: every pool that {@code Pools.obtain} keeps, by class. */
        private final Field pools;

        private Seeds() throws ReflectiveOperationException {
            entityId = open(EntityGroup.class, "lastId");
            lightningSeed = open(Lightning.class, "lastSeed");
            physicsWorlds = open(PhysicsProcess.class, "physics");
            physicsRand = open(PhysicsProcess.PhysicsWorld.class, "rand");
            physicsPending = open(PhysicsProcess.class, "pendingAdds");
            if (physicsPending.getType() != Seq.class) {
                throw new NoSuchFieldException("PhysicsProcess.pendingAdds is not a Seq");
            }
            pendingHeals = open(RegenProjector.class, "mendMap");
            if (pendingHeals.getType() != IntFloatMap.class) {
                throw new NoSuchFieldException("RegenProjector.mendMap is not an IntFloatMap");
            }
            buildSoundTime = open(ConstructBlock.class, "lastPlayed");
            freeQueue = open(Groups.class, "freeQueue");
            pools = open(Pools.class, "typePools");
        }

        static Seeds get() throws Methods.CallError {
            if (found == null) {
                try {
                    found = new Seeds();
                } catch (ReflectiveOperationException | RuntimeException e) {
                    arc.util.Log.err("bulwark reset: cannot reach a field a reset sets", e);
                    throw new Methods.CallError(Protocol.INTERNAL_ERROR,
                            "The plugin cannot reach every field a reset sets in this Mindustry "
                                    + "build, so it cannot start a repeatable run.");
                }
            }
            return found;
        }

        private static Field open(Class<?> owner, String name) throws ReflectiveOperationException {
            Field field = owner.getDeclaredField(name);
            field.setAccessible(true);
            return field;
        }

        /** Set the sources the map's load reads, after Logic.reset has cleared the old map. */
        void beforeLoad(long seed) {
            try {
                emptyPools();
                // PhysicsProcess.reset clears its other lists but not this one. A unit added after
                // the old map's last physics step, such as the builder or a wave's units, would
                // leave its body here, and that body would push the new map's units.
                ((Seq<?>) physicsPending.get(Vars.unitPhysics)).clear();
                // All regen projectors share this map. The first one to update in a tick gives out
                // the heals in it and empties it, and the others then write down theirs for the
                // next tick. With two or more, the old map's last heals would go to the buildings
                // on the same tiles of the new map.
                ((IntFloatMap) pendingHeals.get(null)).clear();
                // Entity ids feed Mathf.randomSeed and the air units' drift, so they start again at 0.
                entityId.setInt(null, 0);
                lightningSeed.setInt(null, 0);
                // ConstructBlock.constructFinish plays the place sound only when shouldPlay finds
                // 32 ms of wall-clock time since the last one, and its pitch, calcPitch, draws
                // from Mathf.rand only when 480 ms have passed since the last build. Both run on
                // a headless server too, so how fast the server ran, and what it ran before this
                // reset, decided whether a build drew. With the time at the largest long, the
                // time since it is always negative: shouldPlay is never true, and nothing sets the
                // time again. A headless server plays no sound, so nothing else changes.
                buildSoundTime.setLong(null, Long.MAX_VALUE);
            } catch (IllegalAccessException e) {
                throw new IllegalStateException(e);
            }
            // Time.time feeds timers and drift. It runs only while the game does, so it starts at 0.
            Time.setInternalTime(0);
            // The map's generation filters draw from Mathf.rand while the map loads.
            Mathf.rand.setSeed(seed);
            GlobalVars.rand.setSeed(stream(seed, 1));
        }

        /**
         * Start every pool empty, as on a fresh server, so the old map's entities cannot change
         * the new map's ids.
         *
         * <p>A pooled entity, such as a bullet, takes a new id from
         * {@code EntityGroup.nextId} twice: once when it is made, and again in its {@code reset},
         * each time it goes back to its pool. {@code Bullet.create} takes one from the pool when
         * the pool has one. So how many ids the game used by a given tick, and so every later
         * unit's id, depended on how full the pools were when the map loaded. And
         * {@code Groups.clear}, which {@code Logic.reset} runs, leaves {@code Groups.freeQueue}
         * as it is: the entities removed in the old map's last tick went back to their pools in
         * the new map's first tick, and each reset took an id there.
         */
        @SuppressWarnings("unchecked")
        private void emptyPools() throws IllegalAccessException {
            ((Seq<Object>) freeQueue.get(null)).clear();
            synchronized (Pools.class) {
                for (Pool<?> pool : ((ObjectMap<Class<?>, Pool<?>>) pools.get(null)).values()) {
                    pool.clear();
                }
            }
        }

        /** Set the sources the map's load made: the physics worlds, one per layer. */
        void afterLoad(long seed) {
            try {
                Object worlds = physicsWorlds.get(Vars.unitPhysics);
                if (worlds == null) {
                    // The world-load event makes them, through AsyncCore. If it did not, make
                    // them now, as init does, so the physics step does not skip every unit.
                    Vars.unitPhysics.init();
                    worlds = physicsWorlds.get(Vars.unitPhysics);
                }
                Object[] layers = (Object[]) worlds;
                for (int i = 0; i < layers.length; i++) {
                    ((Rand) physicsRand.get(layers[i])).setSeed(stream(seed, 2 + i));
                }
            } catch (IllegalAccessException e) {
                throw new IllegalStateException(e);
            }
        }
    }

    /**
     * The seed of one random source. Each source gets its own stream, numbered from 0. Rand.setSeed
     * hashes its seed, so seeds one apart start unrelated sequences.
     */
    static long stream(long seed, int index) {
        return seed + ((long) index << 53);
    }
}
