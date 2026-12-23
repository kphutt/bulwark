package bulwark.mindustry;

import arc.Events;
import java.util.Map;
import mindustry.game.EventType.WorldLoadEvent;

/**
 * The episode counter. It rises by one on every map load, whoever asks for the load: a reset, or
 * the server's console. The observation reports it. The {@code step}, {@code place},
 * {@code remove} and {@code rotate} messages carry the episode their sender last saw, and the plugin refuses one
 * that names another. games/mindustry/protocol.md has the rule.
 *
 * <p>Every message runs on the game thread, and so does a map load. So the check in a message
 * and the action it guards run with no map load between them.
 */
final class Episode {

    /** The episode of the map loaded now. 0 until the server's first map load. */
    private static int current;

    private Episode() {}

    /** Count map loads from now on. Call it once. */
    static void install() {
        Events.on(WorldLoadEvent.class, event -> next());
    }

    /** The episode of the map loaded now. */
    static int current() {
        return current;
    }

    /** Count one map load. */
    static void next() {
        current++;
    }

    /** The {@code episode} param: an integer from 0 to the largest int. */
    static int param(Map<String, Object> params) throws Methods.CallError {
        return Construction.intParam(params, "episode", 0, Integer.MAX_VALUE);
    }

    /**
     * Refuse an action sent for another episode, with the error the clock gives a step that the
     * map's end stopped. Call it after the check that a map is loaded, before the action.
     */
    static void require(int sent, int loaded, String what) throws Methods.CallError {
        if (sent != loaded) {
            throw new Methods.CallError(Clock.MAP_ENDED, "The map changed: this " + what
                    + " was sent for episode " + sent + ", and episode " + loaded + " is loaded now.");
        }
    }
}
