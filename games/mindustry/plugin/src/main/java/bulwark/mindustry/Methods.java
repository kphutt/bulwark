package bulwark.mindustry;

import java.util.LinkedHashMap;
import java.util.Map;
import mindustry.core.Version;

/**
 * The messages the plugin answers. Each one runs on the game thread, so it may read and change
 * game state. Each has a section under Messages in games/mindustry/protocol.md.
 */
final class Methods {

    /** A valid request the plugin will not run, with the error reply's code and message. */
    static final class CallError extends Exception {
        final int code;

        CallError(int code, String message) {
            super(message, null, false, false);
            this.code = code;
        }
    }

    private Methods() {}

    static Object handle(Protocol.Call call) throws CallError {
        return switch (call.method()) {
            case "hello" -> hello(call.params());
            default -> throw new CallError(Protocol.METHOD_NOT_FOUND,
                    "The plugin has no message named \"" + Protocol.echo(call.method()) + "\".");
        };
    }

    /** The protocol version and the Mindustry version, so the adapter can check both. */
    private static Map<String, Object> hello(Map<String, Object> params) throws CallError {
        if (params != null && !params.isEmpty()) {
            throw new CallError(Protocol.INVALID_PARAMS, "hello takes no params.");
        }
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("protocol_version", Protocol.VERSION);
        result.put("mindustry_version", Version.buildString());
        return result;
    }
}
