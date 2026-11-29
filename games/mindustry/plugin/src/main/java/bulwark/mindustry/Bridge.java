package bulwark.mindustry;

import arc.ApplicationListener;
import arc.util.Log;
import java.io.IOException;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.StandardSocketOptions;
import java.nio.ByteBuffer;
import java.nio.channels.ClosedSelectorException;
import java.nio.channels.SelectionKey;
import java.nio.channels.Selector;
import java.nio.channels.ServerSocketChannel;
import java.nio.channels.SocketChannel;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.Iterator;
import java.util.Set;
import java.util.concurrent.ConcurrentLinkedQueue;

/**
 * The socket side of the bridge, and the queues that keep it off the game thread.
 *
 * <p>Two threads share the work, as the bridge doc's Threads section sets out.
 *
 * <ul>
 *   <li>The listener thread owns every socket. It accepts connections, reads frames, checks each
 *       body against the envelope, and puts one item per frame on the request queue. It is the
 *       only thread that writes to a socket. It never reads or changes game state.
 *   <li>The game thread calls {@link #update()} once per game update. It drains the request queue
 *       in order, runs each request, and puts one reply per item on the reply queue.
 * </ul>
 *
 * <p>A frame the listener can answer by itself, such as a body that is not JSON, still goes
 * through the request queue as an item with its reply already made. The game thread passes it
 * straight on. So every reply, the listener's own included, leaves in the order its frame came.
 */
final class Bridge implements ApplicationListener {

    /** Runs one valid request on the game thread and returns its result. */
    interface Handler {
        Object handle(Protocol.Call call) throws Methods.CallError;
    }

    /** One item per frame read, in the order the frames came on a connection. */
    private sealed interface Inbound permits Pending, Answered {}

    /** A valid request, for the game thread to run. */
    private record Pending(Connection connection, Protocol.Call call) implements Inbound {}

    /** A frame the listener already answered. {@code closeAfter} ends the connection once sent. */
    private record Answered(Connection connection, String reply, boolean closeAfter) implements Inbound {}

    /** A reply frame, ready for the listener to send. */
    private record Outbound(Connection connection, byte[] frame, boolean closeAfter) {}

    private static final int READ_BUFFER_BYTES = 64 * 1024;

    /**
     * How long a connection closing after a framing error keeps reading and dropping input. Closing
     * a socket that still holds unread input makes the OS reset it, and a reset can destroy replies
     * the client has not read yet. Draining first lets the close go out as a normal end of stream.
     */
    private static final long DRAIN_MILLIS = 5000;

    /** The longest the listener waits in select, so it notices a drain that ran out of time. */
    private static final long SELECT_MILLIS = 500;

    private final ConcurrentLinkedQueue<Inbound> requests = new ConcurrentLinkedQueue<>();
    private final ConcurrentLinkedQueue<Outbound> replies = new ConcurrentLinkedQueue<>();
    private final Set<Connection> connections = new HashSet<>();
    private final Handler handler;
    private final Selector selector;
    private final ServerSocketChannel server;
    private final Thread listener;
    private volatile boolean running = true;

    private Bridge(Handler handler, int port) throws IOException {
        this.handler = handler;
        selector = Selector.open();
        server = ServerSocketChannel.open();
        try {
            // The loopback address only, so no other machine can reach the bridge.
            server.bind(new InetSocketAddress(InetAddress.getLoopbackAddress(), port));
            server.configureBlocking(false);
            server.register(selector, SelectionKey.OP_ACCEPT);
        } catch (IOException e) {
            server.close();
            selector.close();
            throw e;
        }
        listener = new Thread(this::listen, "bulwark-bridge-listener");
        listener.setDaemon(true);
    }

    /** Bind the loopback address on a port, 0 for any free one, and start the listener thread. */
    static Bridge start(Handler handler, int port) throws IOException {
        Bridge bridge = new Bridge(handler, port);
        bridge.listener.start();
        return bridge;
    }

    /** The address the bridge listens on, with the port the OS gave it. */
    InetSocketAddress address() throws IOException {
        return (InetSocketAddress) server.getLocalAddress();
    }

    // ---- The game thread ----

    /** Drain the request queue in order, on the game thread, once per game update. */
    @Override
    public void update() {
        boolean any = false;
        Inbound item;
        while ((item = requests.poll()) != null) {
            replies.add(answer(item));
            any = true;
        }
        if (any) {
            selector.wakeup();
        }
    }

    @Override
    public void dispose() {
        stop();
    }

    private Outbound answer(Inbound item) {
        if (item instanceof Answered answered) {
            return new Outbound(answered.connection(), Protocol.frame(answered.reply()), answered.closeAfter());
        }
        Pending pending = (Pending) item;
        Protocol.Call call = pending.call();
        String reply;
        try {
            reply = Protocol.resultReply(call.id(), handler.handle(call));
        } catch (Methods.CallError e) {
            reply = Protocol.errorReply(call.id(), e.code, e.getMessage());
        } catch (RuntimeException e) {
            Log.err("bulwark bridge: " + Protocol.echo(call.method()) + " failed", e);
            reply = Protocol.errorReply(call.id(), Protocol.INTERNAL_ERROR,
                    "The plugin failed while running " + Protocol.echo(call.method()) + ".");
        }
        byte[] frame;
        try {
            frame = Protocol.frame(reply);
        } catch (IllegalArgumentException e) {
            frame = Protocol.frame(Protocol.errorReply(call.id(), Protocol.INTERNAL_ERROR,
                    "The reply to " + Protocol.echo(call.method()) + " is larger than the largest body."));
        }
        return new Outbound(pending.connection(), frame, false);
    }

    // ---- The listener thread ----

    private void stop() {
        running = false;
        selector.wakeup();
        try {
            listener.join(2000);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    private void listen() {
        try {
            while (running) {
                selector.select(SELECT_MILLIS);
                Outbound out;
                while ((out = replies.poll()) != null) {
                    out.connection().deliver(out);
                }
                Iterator<SelectionKey> keys = selector.selectedKeys().iterator();
                while (keys.hasNext()) {
                    SelectionKey key = keys.next();
                    keys.remove();
                    handleKey(key);
                }
                long now = System.currentTimeMillis();
                for (Connection connection : new ArrayList<>(connections)) {
                    connection.closeIfDrainExpired(now);
                }
            }
        } catch (IOException | ClosedSelectorException e) {
            if (running) {
                Log.err("bulwark bridge: the listener stopped", e);
            }
        } finally {
            for (Connection connection : new ArrayList<>(connections)) {
                connection.close();
            }
            closeQuietly(server);
            closeQuietly(selector);
        }
    }

    private void handleKey(SelectionKey key) {
        if (!key.isValid()) {
            return;
        }
        if (key.isAcceptable()) {
            accept();
            return;
        }
        Connection connection = (Connection) key.attachment();
        try {
            if (key.isReadable()) {
                connection.onReadable();
            }
            if (key.isValid() && key.isWritable()) {
                connection.flush();
            }
        } catch (IOException e) {
            connection.close();
        } catch (RuntimeException e) {
            // A bug here ends this connection only, never the listener thread and every connection.
            Log.err("bulwark bridge: closing a connection after an unexpected error", e);
            connection.close();
        }
    }

    private void accept() {
        SocketChannel channel = null;
        try {
            channel = server.accept();
            if (channel == null) {
                return;
            }
            InetSocketAddress remote = (InetSocketAddress) channel.getRemoteAddress();
            if (!remote.getAddress().isLoopbackAddress()) {
                // The bind already rules this out. Refuse it here too, in case that ever changes.
                channel.close();
                return;
            }
            channel.configureBlocking(false);
            channel.setOption(StandardSocketOptions.TCP_NODELAY, true);
            SelectionKey key = channel.register(selector, SelectionKey.OP_READ);
            Connection connection = new Connection(channel, key);
            key.attach(connection);
            connections.add(connection);
        } catch (IOException e) {
            Log.err("bulwark bridge: could not accept a connection", e);
            closeQuietly(channel);
        }
    }

    private static void closeQuietly(java.io.Closeable closeable) {
        if (closeable == null) {
            return;
        }
        try {
            closeable.close();
        } catch (IOException ignored) {
            // Nothing more to do: the resource is gone either way.
        }
    }

    /** One client's socket. Only the listener thread touches it. */
    private final class Connection {
        private final SocketChannel channel;
        private final SelectionKey key;
        private final ByteBuffer readBuffer = ByteBuffer.allocate(READ_BUFFER_BYTES);
        private final ByteBuffer prefix = ByteBuffer.allocate(Protocol.PREFIX_BYTES);
        /** The body being read, or null while the prefix is being read. */
        private ByteBuffer body;
        private final ArrayDeque<ByteBuffer> writes = new ArrayDeque<>();
        /** Items put on the request queue whose replies have not come back yet. */
        private int outstanding;
        /** No more frames are read: the client ended its stream, or a frame was bad. */
        private boolean inputDone;
        /** Close once every queued write has gone out. Set by a framing error's reply. */
        private boolean closeWhenFlushed;
        /** Every reply is out and the output is shut. Input is read and dropped until it ends. */
        private boolean draining;
        private long drainDeadline;
        private boolean closed;

        Connection(SocketChannel channel, SelectionKey key) {
            this.channel = channel;
            this.key = key;
        }

        void onReadable() throws IOException {
            if (draining) {
                int dropped = channel.read(readBuffer);
                readBuffer.clear();
                if (dropped < 0) {
                    close();
                }
                return;
            }
            int read = channel.read(readBuffer);
            if (read < 0) {
                if (prefix.position() > 0 || body != null) {
                    // The stream ended part way through a frame. Neither end retries it.
                    close();
                    return;
                }
                stopReading();
                closeIfDone();
                return;
            }
            readBuffer.flip();
            while (readBuffer.hasRemaining() && !inputDone) {
                if (body == null) {
                    transfer(readBuffer, prefix);
                    if (!prefix.hasRemaining()) {
                        int size = prefix.flip().getInt();
                        prefix.clear();
                        if (!Protocol.isValidBodySize(size)) {
                            framingError(size);
                        } else {
                            body = ByteBuffer.allocate(size);
                        }
                    }
                } else {
                    transfer(readBuffer, body);
                    if (!body.hasRemaining()) {
                        byte[] bytes = body.array();
                        body = null;
                        submit(bytes);
                    }
                }
            }
            // Bytes left after a framing error are dropped: the stream can no longer be trusted.
            readBuffer.clear();
        }

        private void submit(byte[] bytes) {
            try {
                enqueue(new Pending(this, Protocol.readRequest(bytes)));
            } catch (Protocol.RequestError e) {
                enqueue(new Answered(this, Protocol.errorReply(e.id, e.code, e.getMessage()), false));
            }
        }

        private void framingError(int size) {
            stopReading();
            String message = "The frame's length prefix is " + size + ", outside the range "
                    + Protocol.MIN_BODY_BYTES + " to " + Protocol.MAX_BODY_BYTES
                    + ", so the plugin is closing the connection.";
            enqueue(new Answered(this, Protocol.errorReply(null, Protocol.INVALID_REQUEST, message), true));
        }

        private void enqueue(Inbound item) {
            outstanding++;
            requests.add(item);
        }

        private void stopReading() {
            inputDone = true;
            if (key.isValid()) {
                key.interestOps(key.interestOps() & ~SelectionKey.OP_READ);
            }
        }

        /** Take a reply from the game thread and start sending it. */
        void deliver(Outbound out) {
            if (closed) {
                return;
            }
            outstanding--;
            writes.add(ByteBuffer.wrap(out.frame()));
            if (out.closeAfter()) {
                closeWhenFlushed = true;
            }
            try {
                flush();
            } catch (IOException e) {
                close();
            }
        }

        void flush() throws IOException {
            while (!writes.isEmpty()) {
                ByteBuffer next = writes.peek();
                channel.write(next);
                if (next.hasRemaining()) {
                    break;
                }
                writes.poll();
            }
            if (!key.isValid()) {
                return;
            }
            if (writes.isEmpty()) {
                key.interestOps(key.interestOps() & ~SelectionKey.OP_WRITE);
            } else {
                key.interestOps(key.interestOps() | SelectionKey.OP_WRITE);
            }
            closeIfDone();
        }

        private void closeIfDone() {
            if (!writes.isEmpty() || draining || closed) {
                return;
            }
            if (closeWhenFlushed) {
                startDraining();
            } else if (inputDone && outstanding == 0) {
                // The client ended its stream, so nothing is left unread. A plain close is clean.
                close();
            }
        }

        /** Send the end of stream after the last reply, then drop input until the client closes. */
        private void startDraining() {
            draining = true;
            drainDeadline = System.currentTimeMillis() + DRAIN_MILLIS;
            try {
                channel.shutdownOutput();
            } catch (IOException e) {
                close();
                return;
            }
            readBuffer.clear();
            if (key.isValid()) {
                key.interestOps(SelectionKey.OP_READ);
            }
        }

        void closeIfDrainExpired(long now) {
            if (draining && now >= drainDeadline) {
                close();
            }
        }

        void close() {
            if (closed) {
                return;
            }
            closed = true;
            connections.remove(this);
            key.cancel();
            closeQuietly(channel);
        }

        private static void transfer(ByteBuffer from, ByteBuffer to) {
            int count = Math.min(from.remaining(), to.remaining());
            to.put(to.position(), from, from.position(), count);
            to.position(to.position() + count);
            from.position(from.position() + count);
        }
    }
}
