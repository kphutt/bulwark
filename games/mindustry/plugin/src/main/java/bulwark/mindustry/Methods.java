package bulwark.mindustry;

import java.util.LinkedHashMap;
import java.util.Map;
import mindustry.core.Version;

/**
 * The messages the plugin answers. Each one runs on the game thread, so it may read and change
 * game state. Each has a section under Messages in games/mindustry/protocol.md.
 */
final class Methods implements Bridge.Handler {

    /** A valid request the plugin will not run, with the error reply's code and message. */
    static final class CallError extends Exception {
        final int code;

        CallError(int code, String message) {
            super(message, null, false, false);
            this.code = code;
        }
    }

    private final Clock clock;
    private final Construction construction = new Construction();

    Methods(Clock clock) {
        this.clock = clock;
    }

    @Override
    public Object handle(Protocol.Call call) throws CallError {
        return switch (call.method()) {
            case "reset" -> Reset.run(clock, call.params());
            case "hello" -> hello(call.params());
            case "step" -> step(call.params());
            case "observe" -> observe(call.params());
            case "place" -> construction.place(call.params());
            case "remove" -> construction.remove(call.params());
            case "rotate" -> construction.rotate(call.params());
            default -> throw new CallError(Protocol.METHOD_NOT_FOUND,
                    "The plugin has no message named \"" + Protocol.echo(call.method()) + "\".");
        };
    }

    /** The protocol version and the Mindustry version, so the adapter can check both. */
    private static Map<String, Object> hello(Map<String, Object> params) throws CallError {
        noParams("hello", params);
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("protocol_version", Protocol.VERSION);
        result.put("mindustry_version", Version.buildString());
        return result;
    }

    /** The game's state: the core, its items, every building and the wave timer. */
    private static Map<String, Object> observe(Map<String, Object> params) throws CallError {
        noParams("observe", params);
        return Observation.read();
    }

    /** Refuse any params, for a message that takes none. An empty object is the same as none. */
    private static void noParams(String method, Map<String, Object> params) throws CallError {
        if (params != null && !params.isEmpty()) {
            throw new CallError(Protocol.INVALID_PARAMS, method + " takes no params.");
        }
    }

    /** The params step takes, all of them required. */
    private static final String[] STEP_PARAMS = {"ticks", "episode"};

    /**
     * Run a step: the params first, then that a map is loaded, then that its episode is the one
     * sent, as place, remove and rotate check them. A refused step runs no tick.
     */
    private Object step(Map<String, Object> params) throws CallError {
        Construction.checkParams("step", params, STEP_PARAMS);
        int ticks = stepTicks(params);
        int episode = Episode.param(params);
        return clock.step(ticks, episode);
    }

    /** The step's {@code ticks} param: an integer from 1 to {@link Clock#MAX_STEP_TICKS}. */
    static int stepTicks(Map<String, Object> params) throws CallError {
        if (!(params.get("ticks") instanceof Json.Num number) || !number.isIntegerLiteral()) {
            throw new CallError(Protocol.INVALID_PARAMS, "ticks must be an integer.");
        }
        String text = number.text();
        boolean negative = text.startsWith("-");
        String digits = negative ? text.substring(1) : text;
        // Eight digits hold MAX_STEP_TICKS. A longer number is out of range however it reads.
        if (digits.length() > 8) {
            throw new CallError(Protocol.INVALID_PARAMS, (negative
                    ? "ticks must be at least 1, got " : "ticks must be at most " + Clock.MAX_STEP_TICKS + ", got ")
                    + Protocol.echo(text) + ".");
        }
        long ticks = Long.parseLong(text);
        if (ticks < 1) {
            throw new CallError(Protocol.INVALID_PARAMS, "ticks must be at least 1, got " + ticks + ".");
        }
        if (ticks > Clock.MAX_STEP_TICKS) {
            throw new CallError(Protocol.INVALID_PARAMS,
                    "ticks must be at most " + Clock.MAX_STEP_TICKS + ", got " + ticks + ".");
        }
        return (int) ticks;
    }
}
