package bulwark.mindustry;

import arc.ApplicationListener;
import arc.Core;
import arc.Events;
import arc.Graphics;
import arc.backend.headless.HeadlessApplication;
import arc.mock.MockGraphics;
import arc.util.Log;
import java.lang.reflect.Field;
import java.util.LinkedHashMap;
import java.util.Map;
import mindustry.Vars;
import mindustry.core.GameState;
import mindustry.core.GameState.State;
import mindustry.game.EventType.GameOverEvent;
import mindustry.game.EventType.ResetEvent;
import mindustry.game.EventType.Trigger;
import mindustry.game.Team;
import mindustry.server.ServerControl;

/**
 * The game's clock under the bridge. The game stays paused, and {@code step} runs a set number of
 * ticks, each exactly 1/60 s of game time, then pauses it again.
 *
 * <p>How it works, from Mindustry v160.8 and the Arc build it pins:
 *
 * <ul>
 *   <li>Arc's {@code HeadlessApplication.mainLoop} runs one frame at a time: posted tasks first,
 *       then {@code update()} on every listener in order, then {@code MockGraphics.updateTime},
 *       which sets the frame's delta time from the wall clock. Between frames it sleeps until the
 *       next 1/60 s mark, from its {@code renderInterval} field.
 *   <li>{@code Logic.update} advances the game only while the state is not {@code paused}. It adds
 *       {@code Core.graphics.getDeltaTime() * 60} to {@code GameState.tick}, and {@code Time.delta},
 *       which entities and the wave timer use, comes from the same delta through the provider that
 *       {@code ServerControl} sets.
 * </ul>
 *
 * <p>So the clock does three things. It swaps {@code Core.graphics} for one whose delta time is
 * always 1/60 s, so every tick is the same length of game time, however long the frame took. It
 * runs first in every frame, before {@code AsyncCore.begin} and {@code Logic.update}, and sets the
 * state to {@code playing} when a step has a tick left to run and to {@code paused} otherwise. It
 * sets the same state again from a {@code Trigger.update} handler, which {@code Logic.update} fires
 * before it checks the pause, so a handler registered before it, such as {@code ServerControl}'s
 * auto-pause, cannot unpause the frame. And while a step runs, it sets the frame wait to zero, so
 * the ticks run back to back.
 *
 * <p>The clock also keeps the map's game over. Every game over in Mindustry v160.8 fires a
 * {@code GameOverEvent}: {@code Logic.checkGameState}, at the end of {@code Logic.update}, when the
 * agent's team has no core left or a team has won, and the server's {@code gameover} command. The
 * clock keeps the first one's winner until {@code Logic.reset} unloads the map, which every map
 * load runs first: a reset and the {@code host} command. A step stops at the end of the tick in
 * which the game ends, and a step on a game that is already over runs no ticks. Both report the
 * game over in their result.
 *
 * <p>The map stays loaded after a game over, until the next reset. In Mindustry v160.8, the
 * server's {@code ServerControl} calls its {@code gameOverListener} on each game over, from its own
 * {@code GameOverEvent} handler, which skips the call when the field is null. That listener is the
 * only caller of {@code ServerControl.play}, which loads the next map after {@code roundExtraTime}
 * seconds of wall-clock time. When the server has no next map, the listener itself closes the
 * server and unloads the map instead.
 * So the clock sets the field to null, and nothing else in the server changes maps by itself.
 *
 * <p>Everything here runs on the game thread.
 */
final class Clock implements ApplicationListener {

    /** The game time one tick advances, in seconds. */
    static final float TICK_SECONDS = 1f / 60f;

    /**
     * The most ticks one step may run. A step holds every later request until it ends, and nothing
     * can cancel it, so the limit bounds how long one request can hold the queue.
     */
    static final int MAX_STEP_TICKS = 1_000_000;

    /** A step was asked for with no map loaded. */
    static final int NO_GAME = -32000;

    /**
     * The map ended, or another one loaded, while a step was running, or a step, place, remove or
     * rotate was sent for another episode than the loaded map's.
     */
    static final int MAP_ENDED = -32001;

    /** The app's frame wait, or null if this app has none the clock can change. */
    private final Field renderInterval;
    private final long normalInterval;

    /** Ticks the running step has still to run. */
    private int remaining;
    /** Ticks the running step has run so far. */
    private int ran;
    /** Ticks the running step was asked for, or 0 when no step runs. */
    private int asked;
    /** The map ended while the step was running. */
    private boolean interrupted;
    /** Whether this frame runs one of a step's ticks. Set by {@link #update()}. */
    private boolean ticking;
    /** The team that won the map's game over, or null while the game is not over. */
    private Team winner;

    private Clock(Field renderInterval, long normalInterval) {
        this.renderInterval = renderInterval;
        this.normalInterval = normalInterval;
    }

    /** A clock for this app. It changes nothing until {@link #install()}. */
    static Clock create() {
        if (Core.app instanceof HeadlessApplication) {
            try {
                Field field = HeadlessApplication.class.getDeclaredField("renderInterval");
                field.setAccessible(true);
                return new Clock(field, field.getLong(Core.app));
            } catch (ReflectiveOperationException | RuntimeException e) {
                Log.err("bulwark clock: cannot change the frame wait, so steps run at 60 ticks a second", e);
            }
        }
        return new Clock(null, 0);
    }

    /**
     * Put the clock in charge of the game's time. Call it once, from the plugin's {@code init},
     * once the bridge listens.
     *
     * <p>The clock adds itself as the first listener of each frame from a posted task. That task
     * runs at the start of the first frame, after the start-up commands such as {@code host} and
     * before any listener's update.
     */
    void install() {
        Core.graphics = new FixedStepGraphics(Core.graphics);
        Events.on(ResetEvent.class, event -> onReset());
        Events.on(GameOverEvent.class, this::onGameOver);
        Episode.install();
        keepMapAfterGameOver();
        // Arc fires handlers in the order they were added, so this one runs after those that
        // Mindustry added at start-up, such as ServerControl's auto-pause.
        Events.run(Trigger.update, this::holdState);
        Core.app.post(() -> Core.app.getListeners().insert(0, this));
    }

    /**
     * Turn off the server's own handler of a game over, which would load its next map on a timer.
     * {@code ServerLauncher.init} adds {@code ServerControl} as a listener before it starts any
     * plugin, so it is there by the time this runs.
     */
    static void keepMapAfterGameOver() {
        boolean found = false;
        for (ApplicationListener listener : Core.app.getListeners()) {
            if (listener instanceof ServerControl control) {
                control.gameOverListener = null;
                found = true;
            }
        }
        if (!found) {
            Log.warn("bulwark clock: no ServerControl, so a game over may still change maps");
        }
    }

    /** Runs first in each frame. Only a step's ticks leave the game unpaused. */
    @Override
    public void update() {
        ticking = false;
        if (!Vars.state.isGame()) {
            return;
        }
        if (remaining > 0) {
            remaining--;
            ran++;
            ticking = true;
        }
        holdState();
    }

    /** Set the state this frame should have: playing for a step's tick, and paused otherwise. */
    private void holdState() {
        GameState state = Vars.state;
        if (state.isGame()) {
            state.set(ticking ? State.playing : State.paused);
        }
    }

    /**
     * Start a step of {@code ticks} ticks. The game thread polls the result once per later frame.
     * If the game is already over, no tick runs, and the result comes back at once.
     *
     * @throws Methods.CallError if no map is loaded, or {@code episode} is not the loaded map's
     */
    Object step(int ticks, int episode) throws Methods.CallError {
        if (!Vars.state.isGame()) {
            throw new Methods.CallError(NO_GAME, "No map is loaded, so there is no game to step.");
        }
        Episode.require(episode, Episode.current(), "step");
        if (winner != null) {
            return result();
        }
        remaining = ticks;
        ran = 0;
        asked = ticks;
        interrupted = false;
        setFrameWait(false);
        return new Bridge.Deferred() {
            @Override
            public Object poll() throws Methods.CallError {
                return Clock.this.poll();
            }

            @Override
            public void cancel() {
                finish();
            }
        };
    }

    /** The step's result once its ticks have run, or null while it is still running. */
    private Object poll() throws Methods.CallError {
        // The console's stop command leaves the map without a reset, so check for that too.
        if (interrupted || !Vars.state.isGame()) {
            int done = ran;
            int total = asked;
            finish();
            throw new Methods.CallError(MAP_ENDED,
                    "The map ended after " + done + " of the " + total + " ticks, so the step stopped.");
        }
        // The bridge polls after Logic.update, so a game over is seen in the tick that ended it.
        if (remaining > 0 && winner == null) {
            return null;
        }
        finish();
        return result();
    }

    /** A step's result: the tick, and whether the game is over and who won. */
    private Map<String, Object> result() {
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("tick", wholeTicks(Vars.state.tick));
        result.put("game_over", winner != null);
        result.put("winner", winner == null ? Json.NULL : winner.name);
        return result;
    }

    /** End the step: pause now, before any other listener sees the game running, and wait again. */
    private void finish() {
        remaining = 0;
        asked = 0;
        interrupted = false;
        if (Vars.state.isGame()) {
            Vars.state.set(State.paused);
        }
        setFrameWait(true);
    }

    /**
     * Start again for a reset: no step running, the game paused if a map is loaded, and the frame
     * wait back on. The bridge serves one request at a time, so no step runs while a reset does.
     */
    void restart() {
        ticking = false;
        ran = 0;
        finish();
    }

    /** Logic.reset fires this when it unloads a map, as the host command does before loading one. */
    private void onReset() {
        winner = null;
        if (asked > 0) {
            interrupted = true;
            remaining = 0;
        }
    }

    /**
     * Keep the first game over's winner. Logic fires one game over per map, but the server's
     * {@code gameover} command can fire more. A game over with no winner counts as won by
     * {@code derelict}, the team Logic names when no team is left.
     */
    private void onGameOver(GameOverEvent event) {
        if (winner == null) {
            winner = event.winner == null ? Team.derelict : event.winner;
            Log.info("bulwark clock: game over, won by " + winner.name
                    + ". The map stays until the next reset.");
        }
    }

    private void setFrameWait(boolean on) {
        if (renderInterval == null) {
            return;
        }
        try {
            renderInterval.setLong(Core.app, on ? normalInterval : 0L);
        } catch (IllegalAccessException e) {
            Log.err("bulwark clock: cannot change the frame wait", e);
        }
    }

    /**
     * The game time in whole ticks, rounded down. Every tick the clock runs adds exactly 1, so on a
     * map started under the plugin it is already whole.
     */
    static long wholeTicks(double tick) {
        return (long) Math.floor(tick);
    }

    /**
     * The app's graphics, except that every frame's delta time is exactly one tick. The frame count
     * and the frame rate still come from the app's own graphics, which {@code EntityGroup} and the
     * server's status line read.
     */
    private static final class FixedStepGraphics extends MockGraphics {
        private final Graphics frames;

        FixedStepGraphics(Graphics frames) {
            this.frames = frames;
        }

        @Override
        public float getDeltaTime() {
            return TICK_SECONDS;
        }

        @Override
        public long getFrameId() {
            return frames.getFrameId();
        }

        @Override
        public int getFramesPerSecond() {
            return frames.getFramesPerSecond();
        }
    }
}
