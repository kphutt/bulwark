package bulwark.mindustry;

import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import mindustry.Vars;
import mindustry.content.Blocks;
import mindustry.game.Team;
import mindustry.type.Item;
import mindustry.world.Block;
import mindustry.world.Build;
import mindustry.world.Tile;

/**
 * The {@code ground} member of the first observation of a reset that asks for it: for every tile,
 * whether the game would take a belt there and which item it yields to a drill. Its section in
 * games/mindustry/protocol.md gives the shape.
 *
 * <p>Open is {@code Build.validPlace} for a 1 by 1 belt of the player's team, the same question the
 * place message asks. The belt is a conveyor, or a duct on a map whose planet does not have
 * conveyors, such as Domain, where the game turns a conveyor down on every tile. Open is false
 * under the map's walls, on deep water and under the core. It can be true under a starting building
 * that the belt may replace. The item is {@code Tile.drop()}: the overlay's ore when there is one,
 * else the floor's item.
 *
 * <p>It reads game state, so call it on the game thread only.
 */
final class Ground {

    private Ground() {}

    /** The ground of the loaded map. */
    static Map<String, Object> read() {
        int width = Vars.world.width();
        int height = Vars.world.height();
        Team team = Vars.state.rules.defaultTeam;
        Block belt = Blocks.conveyor.environmentBuildable() ? Blocks.conveyor : Blocks.duct;
        Item[] drops = new Item[width * height];
        boolean[] open = new boolean[width * height];
        boolean[] present = new boolean[Vars.content.items().size];
        for (int y = 0; y < height; y++) {
            for (int x = 0; x < width; x++) {
                Tile tile = Vars.world.tile(x, y);
                Item drop = tile.drop();
                int at = y * width + x;
                drops[at] = drop;
                open[at] = Build.validPlace(belt, team, x, y, 0);
                if (drop != null) {
                    present[drop.id] = true;
                }
            }
        }
        // The items that occur, in the game's item order, so the list depends on the map alone.
        List<String> items = new ArrayList<>();
        int[] index = new int[present.length];
        for (Item item : Vars.content.items()) {
            if (present[item.id]) {
                items.add(item.name);
                index[item.id] = items.size();
            }
        }
        byte[] tiles = new byte[width * height];
        for (int at = 0; at < tiles.length; at++) {
            int item = drops[at] == null ? 0 : index[drops[at].id];
            tiles[at] = (byte) ((item << 1) | (open[at] ? 1 : 0));
        }
        Map<String, Object> ground = new LinkedHashMap<>();
        ground.put("width", width);
        ground.put("height", height);
        ground.put("items", items);
        ground.put("tiles", Base64.getEncoder().encodeToString(tiles));
        return ground;
    }
}
