package bulwark.mindustry;

import arc.util.Log;
import mindustry.mod.Plugin;

/** The bulwark server plugin. For now it only reports that the server loaded it. */
public class BulwarkPlugin extends Plugin {

    /** The line the plugin logs once the server loads it. server.py's PLUGIN_LOAD_LINE must match it. */
    public static final String LOAD_LINE = "bulwark plugin loaded";

    @Override
    public void init() {
        Log.info(LOAD_LINE);
    }
}
