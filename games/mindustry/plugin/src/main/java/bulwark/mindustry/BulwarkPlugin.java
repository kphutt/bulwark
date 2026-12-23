package bulwark.mindustry;

import arc.Core;
import arc.util.Log;
import java.io.IOException;
import java.net.InetSocketAddress;
import mindustry.mod.Plugin;

/** The bulwark server plugin. It starts the bridge that the Python adapter talks to. */
public class BulwarkPlugin extends Plugin {

    /** The line the plugin logs once the server loads it. server.py's PLUGIN_LOAD_LINE must match it. */
    public static final String LOAD_LINE = "bulwark plugin loaded";

    /** The start of the line logged once the bridge listens. The adapter's LISTENING_LINE must match it. */
    public static final String LISTENING_LINE = "bulwark bridge listening on ";

    /** The environment variable that sets the bridge's port. 0 lets the OS pick a free one. */
    public static final String PORT_VARIABLE = "BULWARK_BRIDGE_PORT";

    /** The bridge's port when PORT_VARIABLE is not set. The adapter's DEFAULT_PORT must match it. */
    public static final int DEFAULT_PORT = 6870;

    @Override
    public void init() {
        Log.info(LOAD_LINE);
        int port;
        try {
            port = port(System.getenv(PORT_VARIABLE));
        } catch (IllegalArgumentException e) {
            Log.err("bulwark bridge not started: " + e.getMessage());
            return;
        }
        try {
            Clock clock = Clock.create();
            Bridge bridge = Bridge.start(new Methods(clock), port);
            // The game stays paused from here on, except for the ticks a step runs.
            clock.install();
            // The ground pathfinder works once per tick on the game thread, not on its own thread.
            Pathing.install();
            // Each building lists its neighbours in a fixed order, not by the JVM's identity hashes.
            Proximity.install();
            // The game thread calls the bridge's update once per frame, to drain its request queue.
            Core.app.addListener(bridge);
            InetSocketAddress address = bridge.address();
            Log.info(LISTENING_LINE + address.getAddress().getHostAddress() + ":" + address.getPort());
        } catch (IOException e) {
            Log.err("bulwark bridge not started: could not listen on port " + port + ": " + e.getMessage());
        }
    }

    /** The port from PORT_VARIABLE's value, or DEFAULT_PORT when it is not set. */
    static int port(String value) {
        if (value == null || value.isEmpty()) {
            return DEFAULT_PORT;
        }
        int port;
        try {
            port = Integer.parseInt(value);
        } catch (NumberFormatException e) {
            throw new IllegalArgumentException(PORT_VARIABLE + " is \"" + value + "\", not a port number");
        }
        if (port < 0 || port > 65535) {
            throw new IllegalArgumentException(PORT_VARIABLE + " is " + port + ", outside 0 to 65535");
        }
        return port;
    }
}
