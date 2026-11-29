package bulwark.mindustry;

import arc.Events;
import arc.struct.IntQueue;
import arc.struct.Seq;
import arc.util.Log;
import arc.util.TaskQueue;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import mindustry.Vars;
import mindustry.ai.Pathfinder;
import mindustry.ai.Pathfinder.Flowfield;
import mindustry.game.EventType.Trigger;
import mindustry.game.EventType.WorldLoadEvent;

/**
 * Runs the ground pathfinder's work on the game thread, once per tick, so a seeded run repeats.
 *
 * <p>How Mindustry v160.8's {@code Pathfinder} works, from its source:
 *
 * <ul>
 *   <li>Each map load starts a thread, {@code Pathfinder.run}. It wakes every 16 ms of wall-clock
 *       time, and only while the game is playing does it run its task queue and then work on each
 *       flow field for at most 8 ms, {@code maxUpdate}, checked against {@code Time.nanos}. A field
 *       that a unit asks for through {@code getField} is set up from that queue.
 *   <li>A changed tile sets {@code needsRefresh}. A {@code Trigger.afterGameUpdate} handler then
 *       refreshes every field's targets and marks every field dirty, at most once every 100 ms of
 *       wall-clock time, {@code refreshIntervalMs}, checked against {@code Time.millis}. The thread
 *       then rebuilds each dirty field.
 * </ul>
 *
 * <p>So how far a field had got by a given tick depended on the machine and on when the thread's
 * wake-ups landed, and two runs of one seed differed once wave 1's ground units walked.
 *
 * <p>This class takes that work over. After each map load it stops the thread and waits for it to
 * end. Then, at the end of every tick, from its own {@code Trigger.afterGameUpdate} handler, it does
 * what one pass of the thread did, with no time budget: it runs the task queue and builds each
 * field in full. It does the refresh too, at most once every {@link #REFRESH_TICKS} ticks, and keeps
 * the game's own wall-clock refresh shut by setting {@code lastRefreshTime} to the largest long, so
 * {@code now - lastRefreshTime} is never 100 or more. Arc runs handlers in the order they were
 * added, and {@code Vars.init} makes the pathfinder before any plugin starts, so the game's handler
 * runs first in each tick and this one after it.
 *
 * <p>It leaves alone what no wave unit on a built-in map uses: {@code ControlPathfinder}, for units
 * a player commands, and the refresh of a field with a positive {@code refreshRate}, which no field
 * that {@code getField} makes in v160.8 has: its only kind, {@code EnemyCoreField}, has a
 * {@code refreshRate} of 0. The core's {@code PositionTarget} has one of 900, but only a mod or a
 * script makes one.
 *
 * <p>Everything here runs on the game thread.
 */
final class Pathing {

    /**
     * The fewest ticks between two refreshes: the game's 100 ms at 60 ticks a second. A refresh
     * runs in a tick only if this many ticks have passed since the last one.
     */
    static final int REFRESH_TICKS = 6;

    /** How long to wait for the pathfinder's thread to end after it is stopped, in milliseconds. */
    private static final long STOP_WAIT_MS = 10_000;

    private static Pathing installed;

    private final Field thread;
    private final Field queue;
    private final Field threadList;
    private final Field mainList;
    private final Field needsRefresh;
    private final Field lastRefreshTime;
    private final Field dirty;
    private final Field frontier;
    private final Method updateTargets;
    private final Method updateFrontier;

    /** Ticks since the last refresh, up to REFRESH_TICKS. */
    private int sinceRefresh = REFRESH_TICKS;

    private Pathing() throws ReflectiveOperationException {
        thread = open(Pathfinder.class, "thread");
        queue = open(Pathfinder.class, "queue");
        threadList = open(Pathfinder.class, "threadList");
        mainList = open(Pathfinder.class, "mainList");
        needsRefresh = open(Pathfinder.class, "needsRefresh");
        lastRefreshTime = open(Pathfinder.class, "lastRefreshTime");
        dirty = open(Flowfield.class, "dirty");
        frontier = open(Flowfield.class, "frontier");
        updateTargets = Pathfinder.class.getDeclaredMethod("updateTargets", Flowfield.class);
        updateTargets.setAccessible(true);
        updateFrontier = Pathfinder.class.getDeclaredMethod("updateFrontier", Flowfield.class, long.class);
        updateFrontier.setAccessible(true);
    }

    private static Field open(Class<?> owner, String name) throws ReflectiveOperationException {
        Field field = owner.getDeclaredField(name);
        field.setAccessible(true);
        return field;
    }

    /**
     * Take over the pathfinder's work. Call it once, from the plugin's {@code init}. If this build
     * lacks a field or method the class needs, it logs why and changes nothing, and {@link #ready()}
     * stays false.
     */
    static void install() {
        Pathing pathing;
        try {
            pathing = new Pathing();
        } catch (ReflectiveOperationException | RuntimeException e) {
            Log.err("bulwark pathing: cannot run the pathfinder on game time", e);
            return;
        }
        Events.on(WorldLoadEvent.class, event -> pathing.onWorldLoad());
        Events.run(Trigger.afterGameUpdate, pathing::tick);
        // No map is loaded yet: the server runs its start-up commands, such as host, after every
        // plugin's init. So the first thread to stop is the one the first map load starts.
        installed = pathing;
    }

    /** Whether the pathfinder runs on game time, so a reset can start a repeatable run. */
    static boolean ready() {
        return installed != null;
    }

    /** After a map load: stop the thread the load started, and start counting refreshes again. */
    private void onWorldLoad() {
        sinceRefresh = REFRESH_TICKS;
        try {
            stopThread();
            lastRefreshTime.setLong(Vars.pathfinder, Long.MAX_VALUE);
        } catch (IllegalAccessException e) {
            throw new IllegalStateException(e);
        }
    }

    /** Stop the pathfinder's thread, if it has one, and wait until it has ended. */
    private void stopThread() throws IllegalAccessException {
        Thread running = (Thread) thread.get(Vars.pathfinder);
        if (running == null) {
            return;
        }
        // The thread ends its loop when its sleep is interrupted. Its sleep comes after each
        // pass, so once it has ended, no pass of it can overlap the game thread's.
        running.interrupt();
        try {
            running.join(STOP_WAIT_MS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
        if (running.isAlive()) {
            Log.err("bulwark pathing: the pathfinder thread did not stop, so runs may not repeat");
        }
    }

    /** The end of a tick: refresh if it is due, then build every flow field in full. */
    private void tick() {
        Pathfinder pathfinder = Vars.pathfinder;
        try {
            if (needsRefresh.getBoolean(pathfinder) && sinceRefresh >= REFRESH_TICKS) {
                refresh(pathfinder);
            }
            if (sinceRefresh < REFRESH_TICKS) {
                sinceRefresh++;
            }
            ((TaskQueue) queue.get(pathfinder)).run();
            for (Flowfield field : flowfields(threadList, pathfinder)) {
                // One pass of Pathfinder.run, with no time limit: -1 builds the field in full. As
                // in that pass, a dirty field is retargeted only once its frontier is empty, which
                // a field registerPath has just set up this tick is not.
                if (dirty.getBoolean(field) && ((IntQueue) frontier.get(field)).size == 0) {
                    updateTargets.invoke(pathfinder, field);
                    dirty.setBoolean(field, false);
                }
                updateFrontier.invoke(pathfinder, field, -1L);
            }
        } catch (ReflectiveOperationException e) {
            throw new IllegalStateException(e);
        }
    }

    /**
     * What the game's own refresh handler does once 100 ms have passed: find each field's targets
     * again, then mark every field dirty, so the next pass rebuilds it.
     */
    private void refresh(Pathfinder pathfinder) throws ReflectiveOperationException {
        needsRefresh.setBoolean(pathfinder, false);
        sinceRefresh = 0;
        for (Flowfield field : flowfields(mainList, pathfinder)) {
            if (field != null && field.needsRefresh()) {
                field.updateTargetPositions();
            }
        }
        // The game posts this to the thread's queue, so it runs after any field set up this tick.
        ((TaskQueue) queue.get(pathfinder)).post(() -> {
            try {
                for (Flowfield field : flowfields(threadList, pathfinder)) {
                    dirty.setBoolean(field, true);
                }
            } catch (IllegalAccessException e) {
                throw new IllegalStateException(e);
            }
        });
    }

    @SuppressWarnings("unchecked")
    private static Seq<Flowfield> flowfields(Field list, Pathfinder pathfinder) throws IllegalAccessException {
        return (Seq<Flowfield>) list.get(pathfinder);
    }
}
