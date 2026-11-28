package bulwark.mindustry;

import java.nio.ByteBuffer;
import java.nio.CharBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;

/**
 * The wire contract in games/mindustry/protocol.md: the frame limits, the request envelope, and the
 * shape of replies. Nothing here touches game state, so the listener thread may call all of it.
 */
final class Protocol {

    /** The protocol version this plugin speaks. The adapter's PROTOCOL_VERSION must match it. */
    static final int VERSION = 1;

    static final int PREFIX_BYTES = 4;
    static final int MIN_BODY_BYTES = 1;
    static final int MAX_BODY_BYTES = 16 * 1024 * 1024;
    static final int MAX_ID = Integer.MAX_VALUE;

    static final int PARSE_ERROR = -32700;
    static final int INVALID_REQUEST = -32600;
    static final int METHOD_NOT_FOUND = -32601;
    static final int INVALID_PARAMS = -32602;
    static final int INTERNAL_ERROR = -32603;

    private static final Set<String> REQUEST_MEMBERS = Set.of("jsonrpc", "id", "method", "params");

    /**
     * A valid request. {@code params} is null when the request left it out.
     */
    record Call(int id, String method, Map<String, Object> params) {}

    /**
     * A request the plugin cannot run, with the error reply to send for it. {@code id} is null when
     * the request's id could not be read.
     */
    static final class RequestError extends Exception {
        final Integer id;
        final int code;

        RequestError(Integer id, int code, String message) {
            super(message, null, false, false);
            this.id = id;
            this.code = code;
        }
    }

    private Protocol() {}

    /** The longest piece of a request that an error message repeats back. */
    static final int MAX_ECHO_CHARS = 64;

    /**
     * A name from a request, shortened for an error message, so the reply can never outgrow the
     * largest body however long the name is.
     */
    static String echo(String name) {
        if (name.length() <= MAX_ECHO_CHARS) {
            return name;
        }
        return name.substring(0, MAX_ECHO_CHARS) + "...";
    }

    /** Whether a length prefix is in range. Anything else is a framing error. */
    static boolean isValidBodySize(int size) {
        return size >= MIN_BODY_BYTES && size <= MAX_BODY_BYTES;
    }

    /** Read a frame's body as a request, or say which error reply it gets. */
    static Call readRequest(byte[] body) throws RequestError {
        String text;
        try {
            CharBuffer chars = StandardCharsets.UTF_8.newDecoder()
                    .onMalformedInput(CodingErrorAction.REPORT)
                    .onUnmappableCharacter(CodingErrorAction.REPORT)
                    .decode(ByteBuffer.wrap(body));
            text = chars.toString();
        } catch (CharacterCodingException e) {
            throw new RequestError(null, PARSE_ERROR, "The body is not valid UTF-8.");
        }
        Object value;
        try {
            value = Json.parse(text);
        } catch (Json.ParseException e) {
            throw new RequestError(null, PARSE_ERROR, "The body is not valid JSON: " + e.getMessage() + ".");
        }
        if (value instanceof java.util.List) {
            throw new RequestError(null, INVALID_REQUEST, "The body is an array, but batches are not used.");
        }
        if (!(value instanceof Map<?, ?> raw)) {
            throw new RequestError(null, INVALID_REQUEST, "The body must be a JSON object.");
        }
        @SuppressWarnings("unchecked")
        Map<String, Object> request = (Map<String, Object>) raw;

        if (!request.containsKey("id")) {
            throw new RequestError(null, INVALID_REQUEST, "The request has no id.");
        }
        Integer id = readId(request.get("id"));
        if (id == null) {
            throw new RequestError(null, INVALID_REQUEST, "The id must be an integer from 0 to " + MAX_ID + ".");
        }
        for (String name : request.keySet()) {
            if (!REQUEST_MEMBERS.contains(name)) {
                throw new RequestError(id, INVALID_REQUEST, "The request has an unknown member \"" + echo(name) + "\".");
            }
        }
        if (!"2.0".equals(request.get("jsonrpc"))) {
            throw new RequestError(id, INVALID_REQUEST, "The jsonrpc member must be the string \"2.0\".");
        }
        if (!(request.get("method") instanceof String method)) {
            throw new RequestError(id, INVALID_REQUEST, "The method member must be a string.");
        }
        Map<String, Object> params = null;
        if (request.containsKey("params")) {
            if (!(request.get("params") instanceof Map<?, ?> rawParams)) {
                throw new RequestError(id, INVALID_REQUEST, "The params member must be an object.");
            }
            @SuppressWarnings("unchecked")
            Map<String, Object> typed = (Map<String, Object>) rawParams;
            params = typed;
        }
        return new Call(id, method, params);
    }

    /** The id as an int, or null if it is not an integer from 0 to MAX_ID. */
    private static Integer readId(Object value) {
        if (!(value instanceof Json.Num number) || !number.isIntegerLiteral()) {
            return null;
        }
        String text = number.text();
        // Ten digits hold MAX_ID. Anything longer is out of range, and is not worth parsing.
        if (text.startsWith("-") || text.length() > 10) {
            return null;
        }
        long parsed = Long.parseLong(text);
        return parsed <= MAX_ID ? (int) parsed : null;
    }

    /** The body of a reply that carries a result. */
    static String resultReply(int id, Object result) {
        Map<String, Object> reply = new LinkedHashMap<>();
        reply.put("jsonrpc", "2.0");
        reply.put("id", id);
        reply.put("result", result);
        return Json.write(reply);
    }

    /** The body of an error reply. A null id goes out as the JSON value null. */
    static String errorReply(Integer id, int code, String message) {
        Map<String, Object> error = new LinkedHashMap<>();
        error.put("code", code);
        error.put("message", message);
        Map<String, Object> reply = new LinkedHashMap<>();
        reply.put("jsonrpc", "2.0");
        reply.put("id", id == null ? Json.NULL : id);
        reply.put("error", error);
        return Json.write(reply);
    }

    /** A whole frame: the 4-byte big-endian prefix, then the body in UTF-8. */
    static byte[] frame(String body) {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        if (!isValidBodySize(bytes.length)) {
            throw new IllegalArgumentException("a reply body of " + bytes.length + " bytes is out of range");
        }
        return ByteBuffer.allocate(PREFIX_BYTES + bytes.length).putInt(bytes.length).put(bytes).array();
    }
}
