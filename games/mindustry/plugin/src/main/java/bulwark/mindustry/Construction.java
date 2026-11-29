package bulwark.mindustry;

import java.util.LinkedHashMap;
import java.util.Map;
import mindustry.Vars;
import mindustry.ai.types.BuilderAI;
import mindustry.content.Blocks;
import mindustry.entities.units.BuildPlan;
import mindustry.game.Team;
import mindustry.gen.Unit;
import mindustry.type.ItemStack;
import mindustry.type.UnitType;
import mindustry.world.Block;
import mindustry.world.Build;
import mindustry.world.Tile;
import mindustry.world.blocks.ConstructBlock.ConstructBuild;
import mindustry.world.blocks.storage.CoreBlock;
import mindustry.world.blocks.storage.CoreBlock.CoreBuild;

/**
 * The {@code place} message: ask the game to build a block under its normal rules. Its section in
 * games/mindustry/protocol.md gives the params, the reply and every reason a placement is refused.
 *
 * <p>In Mindustry v160.8 only a unit builds. {@code ConstructBuild.construct}, the one method that
 * moves a construction site's progress and takes its items from the core, is called only from
 * {@code BuilderComp.updateBuildLogic}, which runs as part of a unit's update and works through
 * that unit's queue of build plans. A server with no player has no unit for the agent's team:
 * {@code CoreBlock.playerSpawn} makes one only for a player, and {@code UnitComp.update} removes a
 * unit spawned by the core once no player controls it.
 *
 * <p>So the plugin keeps one builder for the team, the unit a player would get from the core: one
 * of the core block's {@code unitType}, such as {@code beta} for {@code core-foundation}, made at
 * the core the way {@code CoreBlock.playerSpawn} makes one, but not marked as spawned by the core,
 * so the game keeps it. Its controller is Mindustry's own {@code BuilderAI}, which flies the unit
 * to the first plan in its queue and stays in build range while {@code BuilderComp} builds it.
 * {@code onlyAssist} is set, so the builder never picks up the team's broken-block plans on its
 * own and builds only what the agent placed. A new builder is made the first time it is needed, and
 * again whenever the last one has died.
 *
 * <p>Everything here runs on the game thread.
 */
final class Construction {

    /** The largest tile coordinate a param may name. Mindustry keeps tile coordinates in shorts. */
    static final int MAX_COORDINATE = Short.MAX_VALUE;

    /** The params place takes, all of them required. */
    private static final String[] PARAMS = {"block", "x", "y", "rotation"};

    /** A place request whose params are valid. The block exists, but may not be placeable. */
    record Request(Block block, int x, int y, int rotation) {}

    /**
     * The unit that builds the agent's plans, or null until the first accepted place. A new map
     * removes every unit, so after one this unit is no longer valid and a new one is made.
     */
    private Unit builder;

    /**
     * Run a place request: refuse it with a reason, or queue its plan on the team's builder.
     *
     * @throws Methods.CallError if a param is wrong or no map is loaded
     */
    Map<String, Object> place(Map<String, Object> params) throws Methods.CallError {
        Request request = parse(params);
        if (!Vars.state.isGame()) {
            throw new Methods.CallError(Clock.NO_GAME, "No map is loaded, so there is nowhere to place a block.");
        }
        Team team = Vars.state.rules.defaultTeam;
        CoreBuild core = firstCore(team);
        String reason = refusal(request, team, core);
        if (reason != null) {
            return refused(reason);
        }
        Unit unit = builder(team, core);
        if (unit == null) {
            return refused("The team is at its unit cap, so there is no unit to build with.");
        }
        unit.addBuild(new BuildPlan(request.x(), request.y(), request.rotation(), request.block()));
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("accepted", true);
        return result;
    }

    private static Map<String, Object> refused(String reason) {
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("accepted", false);
        result.put("reason", reason);
        return result;
    }

    /** Check the params: exactly block, x, y and rotation, each of the right type and range. */
    static Request parse(Map<String, Object> params) throws Methods.CallError {
        if (params == null || params.isEmpty()) {
            throw new Methods.CallError(Protocol.INVALID_PARAMS, "place needs block, x, y and rotation params.");
        }
        for (String name : params.keySet()) {
            if (!isParam(name)) {
                throw new Methods.CallError(Protocol.INVALID_PARAMS,
                        "place has an unknown param \"" + Protocol.echo(name) + "\".");
            }
        }
        for (String name : PARAMS) {
            if (!params.containsKey(name)) {
                throw new Methods.CallError(Protocol.INVALID_PARAMS, "place needs a " + name + " param.");
            }
        }
        if (!(params.get("block") instanceof String name)) {
            throw new Methods.CallError(Protocol.INVALID_PARAMS, "block must be a string.");
        }
        Block block = Vars.content.block(name);
        if (block == null) {
            throw new Methods.CallError(Protocol.INVALID_PARAMS,
                    "There is no block named \"" + Protocol.echo(name) + "\".");
        }
        int x = intParam(params, "x", 0, MAX_COORDINATE);
        int y = intParam(params, "y", 0, MAX_COORDINATE);
        int rotation = intParam(params, "rotation", 0, 3);
        return new Request(block, x, y, rotation);
    }

    private static boolean isParam(String name) {
        for (String param : PARAMS) {
            if (param.equals(name)) {
                return true;
            }
        }
        return false;
    }

    /** An integer param from {@code min} to {@code max}, written with no fraction or exponent. */
    static int intParam(Map<String, Object> params, String name, int min, int max) throws Methods.CallError {
        if (!(params.get(name) instanceof Json.Num number) || !number.isIntegerLiteral()) {
            throw new Methods.CallError(Protocol.INVALID_PARAMS, name + " must be an integer.");
        }
        String text = number.text();
        boolean negative = text.startsWith("-");
        String digits = negative ? text.substring(1) : text;
        // Eighteen digits always fit a long. A longer number is out of range however it reads.
        long value = digits.length() > 18 ? (negative ? Long.MIN_VALUE : Long.MAX_VALUE) : Long.parseLong(text);
        if (value < min) {
            throw new Methods.CallError(Protocol.INVALID_PARAMS,
                    name + " must be at least " + min + ", got " + Protocol.echo(text) + ".");
        }
        if (value > max) {
            throw new Methods.CallError(Protocol.INVALID_PARAMS,
                    name + " must be at most " + max + ", got " + Protocol.echo(text) + ".");
        }
        return (int) value;
    }

    /**
     * Why the game would not build this plan, or null if it would. The checks are the ones
     * {@code BuilderComp.updateBuildLogic} makes before it starts a plan, plus one of the plugin's
     * own: the core must hold what the build still needs now, where the game itself would start
     * the plan with one of each item and wait for the rest. For a new site that is the block's
     * whole cost. For a site of the same block already part built, it is what is left to pay.
     */
    static String refusal(Request request, Team team, CoreBuild core) {
        Block block = request.block();
        if (core == null) {
            return "The team has no core, so no unit can build.";
        }
        UnitType unitType = ((CoreBlock) core.block).unitType;
        if (unitType.buildSpeed <= 0f) {
            return "The core's unit, " + unitType.name + ", cannot build.";
        }
        // BuilderComp builds only a plan whose block passes this test, for a team that is not the
        // wave team.
        if (!(block.unlockedNowHost() && block.environmentBuildable() && block.isPlaceable())) {
            return block.name + " is not a block the team can build on this map.";
        }
        if (!Build.validPlace(block, team, request.x(), request.y(), request.rotation())) {
            return whyNotValid(request, team);
        }
        if (!(Vars.state.rules.infiniteResources || team.rules().infiniteResources)) {
            float built = builtShare(request, team);
            for (ItemStack stack : block.requirements) {
                int cost = Math.round(stack.amount * Vars.state.rules.buildCostMultiplier);
                // ConstructBuild.construct takes each item in step with the progress, so a site
                // has paid about its progress times the cost, rounded down.
                int owed = cost - (int) Math.floor(cost * built);
                int have = core.items.get(stack.item);
                if (have < owed) {
                    return built > 0f
                            ? block.name + " still needs " + owed + " " + stack.item.name + " to finish, but the core has " + have + "."
                            : block.name + " costs " + cost + " " + stack.item.name + ", but the core has " + have + ".";
                }
            }
        }
        return null;
    }

    /**
     * How much of the block is already built on its tile: the progress of a construction site of
     * the same block and team there, which the plan carries on, or 0 for a new site.
     */
    private static float builtShare(Request request, Team team) {
        Tile tile = Vars.world.tile(request.x(), request.y());
        if (tile != null
                && tile.build instanceof ConstructBuild site
                && site.tile == tile
                && site.team == team
                && site.current == request.block()) {
            return site.progress;
        }
        return 0f;
    }

    /**
     * The reason {@code Build.validPlace} gave false. It names the cause when it is one of the
     * common ones: the block would reach past the map's edge, a covered tile holds something the
     * block cannot replace, or a unit stands in the way. Otherwise it says the game's rules do not
     * allow it.
     */
    private static String whyNotValid(Request request, Team team) {
        Block block = request.block();
        String at = block.name + " at (" + request.x() + ", " + request.y() + ")";
        // The tiles a block covers, as Build.validPlaceIgnoreUnits and Tile.getLinkedTilesAs count them.
        int offset = -(block.size - 1) / 2;
        for (int dy = 0; dy < block.size; dy++) {
            for (int dx = 0; dx < block.size; dx++) {
                if (Vars.world.tile(request.x() + offset + dx, request.y() + offset + dy) == null) {
                    return at + " would reach past the edge of the map.";
                }
            }
        }
        for (int dy = 0; dy < block.size; dy++) {
            for (int dx = 0; dx < block.size; dx++) {
                Tile check = Vars.world.tile(request.x() + offset + dx, request.y() + offset + dy);
                Block there = check.block();
                if (check.build != null) {
                    if (!block.canReplace(there) && !check.build.canBeReplaced(block)) {
                        return at + " would overlap " + there.name + " at ("
                                + check.build.tileX() + ", " + check.build.tileY() + ").";
                    }
                } else if (there != Blocks.air && !there.alwaysReplace) {
                    return at + " would overlap " + there.name + " at (" + check.x + ", " + check.y + ").";
                }
            }
        }
        if (Build.validPlaceIgnoreUnits(block, team, request.x(), request.y(), request.rotation(), true, true)) {
            return "A unit is in the way of " + at + ".";
        }
        return "The game's placement rules do not allow " + at + ".";
    }

    /** The team's builder, made at the core if there is none alive, or null if the unit cap kills it. */
    private Unit builder(Team team, CoreBuild core) {
        if (builder != null && builder.isValid() && builder.team() == team) {
            return builder;
        }
        UnitType type = ((CoreBlock) core.block).unitType;
        Unit unit = type.create(team);
        unit.set(core);
        unit.rotation(90f);
        BuilderAI ai = new BuilderAI();
        ai.onlyAssist = true;
        unit.controller(ai);
        // UnitComp.add kills a unit that takes its team over the unit cap.
        unit.add();
        if (!unit.isValid()) {
            return null;
        }
        builder = unit;
        return unit;
    }

    /** The team's core lowest in tile order, the one observe reports, or null if it has none. */
    private static CoreBuild firstCore(Team team) {
        CoreBuild first = null;
        for (CoreBuild core : team.data().cores) {
            if (first == null || Observation.TILE_ORDER.compare(core, first) < 0) {
                first = core;
            }
        }
        return first;
    }
}
