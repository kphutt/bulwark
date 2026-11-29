package bulwark.mindustry;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * A strict JSON reader and a small JSON writer, for the bridge's message bodies.
 *
 * <p>The reader accepts exactly the grammar of RFC 8259 and nothing more: no comments, no trailing
 * commas, no single quotes, no NaN, no leading zeros, no byte order mark. Arc's own JSON readers
 * are lenient, so they would accept bodies the protocol calls invalid. The reader also refuses an
 * object that repeats a member name, so a request can never carry two different ids.
 *
 * <p>Values map to Java types as: object to {@code Map<String, Object>} in member order, array to
 * {@code List<Object>}, string to {@code String}, number to {@link Num}, true and false to
 * {@code Boolean}, and null to {@link #NULL}.
 */
final class Json {

    /** The JSON value null. A Java null never appears in a parsed value. */
    static final Object NULL = new Object() {
        @Override
        public String toString() {
            return "null";
        }
    };

    /** Objects and arrays nested deeper than this are refused, so a body cannot overflow the stack. */
    static final int MAX_DEPTH = 512;

    /**
     * A JSON number, kept as its source text. It is parsed only when a caller asks, so a number
     * with a million digits costs nothing unless someone reads it.
     */
    record Num(String text) {

        /** Whether the number is written with no fraction and no exponent. */
        boolean isIntegerLiteral() {
            return text.indexOf('.') < 0 && text.indexOf('e') < 0 && text.indexOf('E') < 0;
        }
    }

    /** The text is not valid JSON. The message says why, as a sentence fragment. */
    static final class ParseException extends Exception {
        ParseException(String message) {
            super(message, null, false, false);
        }
    }

    private Json() {}

    /** Parse one JSON value that fills the whole text, with optional whitespace around it. */
    static Object parse(String text) throws ParseException {
        Reader reader = new Reader(text);
        reader.skipWhitespace();
        Object value = reader.value(0);
        reader.skipWhitespace();
        if (reader.pos != text.length()) {
            throw reader.error("there is more text after the JSON value");
        }
        return value;
    }

    /**
     * Write a value made of the types {@link #parse} returns, plus Integer, Long, a finite Float
     * and null.
     */
    static String write(Object value) {
        StringBuilder out = new StringBuilder();
        write(out, value);
        return out.toString();
    }

    private static void write(StringBuilder out, Object value) {
        if (value == null || value == NULL) {
            out.append("null");
        } else if (value instanceof Boolean || value instanceof Integer || value instanceof Long) {
            out.append(value);
        } else if (value instanceof Float number) {
            float f = number;
            if (!Float.isFinite(f)) {
                throw new IllegalArgumentException("cannot write the float " + f + " as JSON");
            }
            // Float.toString always writes a digit before and after the point, and its exponent
            // form, such as 1.0E10, is valid JSON. Its output is fixed for a given JDK.
            out.append(Float.toString(f));
        } else if (value instanceof Num number) {
            out.append(number.text());
        } else if (value instanceof String string) {
            quote(out, string);
        } else if (value instanceof Map<?, ?> map) {
            out.append('{');
            boolean first = true;
            for (Map.Entry<?, ?> entry : map.entrySet()) {
                if (!first) {
                    out.append(',');
                }
                first = false;
                quote(out, (String) entry.getKey());
                out.append(':');
                write(out, entry.getValue());
            }
            out.append('}');
        } else if (value instanceof List<?> list) {
            out.append('[');
            for (int i = 0; i < list.size(); i++) {
                if (i > 0) {
                    out.append(',');
                }
                write(out, list.get(i));
            }
            out.append(']');
        } else {
            throw new IllegalArgumentException("cannot write a " + value.getClass().getName() + " as JSON");
        }
    }

    private static void quote(StringBuilder out, String string) {
        out.append('"');
        for (int i = 0; i < string.length(); i++) {
            char c = string.charAt(i);
            switch (c) {
                case '"' -> out.append("\\\"");
                case '\\' -> out.append("\\\\");
                case '\b' -> out.append("\\b");
                case '\f' -> out.append("\\f");
                case '\n' -> out.append("\\n");
                case '\r' -> out.append("\\r");
                case '\t' -> out.append("\\t");
                default -> {
                    if (c < 0x20) {
                        unicodeEscape(out, c);
                    } else if (Character.isHighSurrogate(c)
                            && i + 1 < string.length()
                            && Character.isLowSurrogate(string.charAt(i + 1))) {
                        out.append(c).append(string.charAt(++i));
                    } else if (Character.isSurrogate(c)) {
                        // A lone surrogate has no UTF-8 encoding, so it goes out as an escape.
                        unicodeEscape(out, c);
                    } else {
                        out.append(c);
                    }
                }
            }
        }
        out.append('"');
    }

    private static void unicodeEscape(StringBuilder out, char c) {
        out.append(String.format("\\u%04x", (int) c));
    }

    private static final class Reader {
        private final String text;
        private int pos;

        Reader(String text) {
            this.text = text;
        }

        ParseException error(String reason) {
            return new ParseException(reason + " at character " + pos);
        }

        void skipWhitespace() {
            while (pos < text.length()) {
                char c = text.charAt(pos);
                if (c != ' ' && c != '\t' && c != '\n' && c != '\r') {
                    return;
                }
                pos++;
            }
        }

        Object value(int depth) throws ParseException {
            if (pos >= text.length()) {
                throw error("the text ends where a value should start");
            }
            char c = text.charAt(pos);
            if (c == '{') {
                return object(depth + 1);
            } else if (c == '[') {
                return array(depth + 1);
            } else if (c == '"') {
                return string();
            } else if (c == 't') {
                literal("true");
                return Boolean.TRUE;
            } else if (c == 'f') {
                literal("false");
                return Boolean.FALSE;
            } else if (c == 'n') {
                literal("null");
                return NULL;
            } else if (c == '-' || isDigit(c)) {
                return number();
            }
            throw error("a value cannot start with " + describe(c));
        }

        private Map<String, Object> object(int depth) throws ParseException {
            checkDepth(depth);
            pos++;
            Map<String, Object> members = new LinkedHashMap<>();
            skipWhitespace();
            if (peek() == '}') {
                pos++;
                return members;
            }
            while (true) {
                skipWhitespace();
                if (peek() != '"') {
                    throw error("an object member must start with a quoted name");
                }
                int nameStart = pos;
                String name = string();
                if (members.containsKey(name)) {
                    pos = nameStart;
                    throw error("the object repeats the member name \"" + name + "\"");
                }
                skipWhitespace();
                expect(':');
                skipWhitespace();
                members.put(name, value(depth));
                skipWhitespace();
                char c = peek();
                if (c == ',') {
                    pos++;
                } else if (c == '}') {
                    pos++;
                    return members;
                } else {
                    throw error("an object member must be followed by a comma or a closing brace");
                }
            }
        }

        private List<Object> array(int depth) throws ParseException {
            checkDepth(depth);
            pos++;
            List<Object> items = new ArrayList<>();
            skipWhitespace();
            if (peek() == ']') {
                pos++;
                return items;
            }
            while (true) {
                skipWhitespace();
                items.add(value(depth));
                skipWhitespace();
                char c = peek();
                if (c == ',') {
                    pos++;
                } else if (c == ']') {
                    pos++;
                    return items;
                } else {
                    throw error("an array item must be followed by a comma or a closing bracket");
                }
            }
        }

        private void checkDepth(int depth) throws ParseException {
            if (depth > MAX_DEPTH) {
                throw error("objects and arrays nest deeper than " + MAX_DEPTH + " levels");
            }
        }

        private String string() throws ParseException {
            pos++;
            StringBuilder out = new StringBuilder();
            while (true) {
                if (pos >= text.length()) {
                    throw error("a string is not closed");
                }
                char c = text.charAt(pos);
                if (c == '"') {
                    pos++;
                    return out.toString();
                } else if (c == '\\') {
                    pos++;
                    out.append(escape());
                } else if (c < 0x20) {
                    throw error("a string holds an unescaped control character");
                } else {
                    out.append(c);
                    pos++;
                }
            }
        }

        private char escape() throws ParseException {
            if (pos >= text.length()) {
                throw error("a string is not closed");
            }
            char c = text.charAt(pos++);
            switch (c) {
                case '"':
                    return '"';
                case '\\':
                    return '\\';
                case '/':
                    return '/';
                case 'b':
                    return '\b';
                case 'f':
                    return '\f';
                case 'n':
                    return '\n';
                case 'r':
                    return '\r';
                case 't':
                    return '\t';
                case 'u':
                    int code = 0;
                    for (int i = 0; i < 4; i++) {
                        if (pos >= text.length() || !isAsciiHex(text.charAt(pos))) {
                            throw error("a \\u escape needs four hex digits");
                        }
                        code = code * 16 + Character.digit(text.charAt(pos), 16);
                        pos++;
                    }
                    return (char) code;
                default:
                    pos--;
                    throw error("a string holds the unknown escape \\" + c);
            }
        }

        private Num number() throws ParseException {
            int start = pos;
            if (peek() == '-') {
                pos++;
            }
            if (peek() == '0') {
                pos++;
            } else if (isDigit(peek()) && peek() != '0') {
                digits();
            } else {
                throw error("a number needs a digit");
            }
            if (peek() == '.') {
                pos++;
                if (!isDigit(peek())) {
                    throw error("a number's fraction needs a digit");
                }
                digits();
            }
            if (peek() == 'e' || peek() == 'E') {
                pos++;
                if (peek() == '+' || peek() == '-') {
                    pos++;
                }
                if (!isDigit(peek())) {
                    throw error("a number's exponent needs a digit");
                }
                digits();
            }
            return new Num(text.substring(start, pos));
        }

        private void digits() {
            while (isDigit(peek())) {
                pos++;
            }
        }

        private void literal(String word) throws ParseException {
            if (!text.startsWith(word, pos)) {
                throw error("a value cannot start with " + describe(text.charAt(pos)));
            }
            pos += word.length();
        }

        private void expect(char c) throws ParseException {
            if (peek() != c) {
                throw error("expected '" + c + "'");
            }
            pos++;
        }

        /** The next character, or 0 at the end of the text. A real 0 is refused by every caller. */
        private char peek() {
            return pos < text.length() ? text.charAt(pos) : 0;
        }

        private static boolean isDigit(char c) {
            return c >= '0' && c <= '9';
        }

        private static boolean isAsciiHex(char c) {
            return isDigit(c) || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
        }

        private static String describe(char c) {
            if (c >= 0x21 && c < 0x7f) {
                return "'" + c + "'";
            }
            return String.format("U+%04X", (int) c);
        }
    }
}
