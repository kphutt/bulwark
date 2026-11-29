package bulwark.mindustry;

import arc.Core;
import arc.math.Mathf;
import arc.math.Rand;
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
import mindustry.logic.GlobalVars;
import mindustry.maps.MapException;
import mindustry.server.ServerControl;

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
    record Params(String map, long seed, String mode) {}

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
        return new Params(map, seed, mode(params.get("settings")));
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
            if (!name.equals("mode")) {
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

        // A game over schedules the next map on a timer. A reset must not be replaced by it.
        for (Object listener : Core.app.getListeners()) {
            if (listener instanceof ServerControl control) {
                control.cancelPlayTask();
                control.inGameOverWait = false;
            }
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
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("map", map.plainName());
        result.put("seed", params.seed());
        result.put("settings", settings);
        result.put("observation", Observation.read());
        return result;
    }

    private static Methods.CallError invalid(String message) {
        return new Methods.CallError(Protocol.INVALID_PARAMS, message);
    }

    /**
     * The random sources and counters a reset sets, and the private fields it reaches them by. The
     * bridge doc's Seeding section lists every random source in Mindustry v160.8 and says why each
     * one is or is not here.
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

        private Seeds() throws ReflectiveOperationException {
            entityId = open(EntityGroup.class, "lastId");
            lightningSeed = open(Lightning.class, "lastSeed");
            physicsWorlds = open(PhysicsProcess.class, "physics");
            physicsRand = open(PhysicsProcess.PhysicsWorld.class, "rand");
        }

        static Seeds get() throws Methods.CallError {
            if (found == null) {
                try {
                    found = new Seeds();
                } catch (ReflectiveOperationException | RuntimeException e) {
                    arc.util.Log.err("bulwark reset: cannot reach a random source", e);
                    throw new Methods.CallError(Protocol.INTERNAL_ERROR,
                            "The plugin cannot reach every random source in this Mindustry build, "
                                    + "so it cannot start a repeatable run.");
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
                // Entity ids feed Mathf.randomSeed and the air units' drift, so they start again at 0.
                entityId.setInt(null, 0);
                lightningSeed.setInt(null, 0);
            } catch (IllegalAccessException e) {
                throw new IllegalStateException(e);
            }
            // Time.time feeds timers and drift. It runs only while the game does, so it starts at 0.
            Time.setInternalTime(0);
            // The map's generation filters draw from Mathf.rand while the map loads.
            Mathf.rand.setSeed(seed);
            GlobalVars.rand.setSeed(stream(seed, 1));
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
