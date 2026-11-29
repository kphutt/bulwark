---
type: reference
status: active
created: 2026-11-28
---

# Mindustry bridge protocol

This page is the wire contract between the Java plugin on the Mindustry server and the Python adapter. It covers the framing and the envelope that every message shares. Each message gets its own section under [Messages](#messages), added with the code that handles it. The [bridge doc](../../docs/design/mindustry-bridge.md) explains why the bridge exists and how it is built.

This page describes protocol version 1. The plugin and the adapter are written to this page, so a change here means changing both ends. The plugin's code is in `plugin/`, and the adapter's framing, envelope and client modules are in `adapter/src/bulwark_mindustry/`.

## Connection

- The adapter connects to the plugin over TCP on the loopback address. The plugin accepts no connection on any other address.
- The plugin listens on port 6870, unless the environment variable `BULWARK_BRIDGE_PORT` names another. A value of `0` lets the operating system pick a free port. Once it listens, the plugin logs the line `bulwark bridge listening on 127.0.0.1:<port>` with the port it got.
- One connection carries one client. Both ends send frames on it, and nothing else.
- The adapter sends requests. The plugin sends only replies, one per request, in the order the requests came. The plugin never sends a message nobody asked for.
- The adapter may send a request before the previous reply has come back. The replies still come back in request order.
- The plugin serves requests one at a time, across every connection, in the order they came. A request that runs over several game updates, such as [step](#step), holds every later request, on any connection, until it ends.

## Framing

Every message on the socket is one frame: a 4-byte length prefix, then a body of exactly that many bytes.

| Part | Rule |
|---|---|
| Prefix width | 4 bytes |
| Prefix byte order | Big-endian, also called network byte order: the most significant byte comes first |
| Prefix type | A signed 32-bit integer, two's complement |
| Prefix value | The number of bytes in the body. It does not count the prefix itself |
| Smallest body | 1 byte |
| Largest body | 16 MiB, which is 16,777,216 bytes |
| Body | One JSON value, per RFC 8259, encoded in UTF-8 with no byte order mark |

The frame for the body `{}`, which is 2 bytes, is 6 bytes long. In hex:

```text
00 00 00 02 7b 7d
```

### Why these choices

Both ends read the prefix in a single call, with no parsing.

- Java's `DataOutputStream.writeInt` writes a 4-byte, big-endian, signed integer, and `DataInputStream.readInt` reads one back. `readFully` then reads the body. These are the plain Java streams the plugin already has, so the plugin needs no extra library to frame a message.
- Python's `struct` module reads the same prefix with the format `>i`, and `asyncio.StreamReader.readexactly` reads exactly the prefix, then exactly the body. It raises `IncompleteReadError` if the stream ends part way through.
- The prefix is signed because Java's `int` is signed. The largest body is far below 2^31, so a valid prefix reads as the same positive number on both ends. A prefix with its top bit set reads as negative in Java and fails the size check, which is the behavior we want.

Other length-prefixed protocols made the same choice. The Kafka wire protocol starts every request and response with a 4-byte, big-endian, signed size that does not count itself. Netty's `LengthFieldBasedFrameDecoder`, a common Java framing helper, is often set up with the same shape. PostgreSQL's wire protocol also uses a 4-byte big-endian length, though its length counts itself.

The Language Server Protocol frames its JSON with a text header instead, `Content-Length: <n>` followed by a blank line. That suits a protocol that runs over a process's standard input and output and may grow more headers. Here it would only add work. Each end would have to read and parse a line of text before it knew the body's size, and the bridge has no other headers to send.

The largest body allows for the biggest observation the plan describes: every unit and building on a large map as JSON, with room for a per-tile map grid. A body near the limit takes milliseconds to send over loopback. The limit protects both ends from a bad prefix that would make them allocate gigabytes. If an observation ever needs more, raising the limit is a change to this page and to both ends.

### Bad frames

A receiver checks each prefix before it reads the body.

- A prefix below 1 or above the largest body is a framing error. The receiver cannot trust the rest of the stream, so it stops reading and closes the connection. Before it closes, the plugin sends the replies to every request it had already read, then an error reply with code `-32600` and an `id` of `null`, if it can. It then ends its side of the stream, and reads and drops whatever the adapter still sends, for up to 5 seconds or until the adapter closes. Closing with unread input would make the operating system reset the connection, and a reset can destroy replies the adapter has not read yet.
- A stream that ends part way through a prefix or a body ends the connection. Neither end retries a partial frame.
- A body that is not valid UTF-8, or not valid JSON, is an error in that message only. The frame was read in full, so the stream is still in step. The plugin replies with code `-32700` and an `id` of `null`, and the connection stays open. The plugin also treats as invalid JSON an object that repeats a member name, and objects and arrays nested more than 512 levels deep.

An error reply with an `id` of `null` takes its place in the reply order like any other reply. It goes out only after the replies to every earlier request, so the adapter can tell from the order which request it answers.

### Sending a frame

A sender encodes the whole body first, so it knows its length, then writes the prefix and the body together and flushes. On the plugin, the listener thread is the only thread that writes to the socket, so frames never interleave. In outline:

```java
byte[] body = json.getBytes(StandardCharsets.UTF_8);
out.writeInt(body.length);
out.write(body);
out.flush();
```

```python
body = json.dumps(message, ensure_ascii=False, allow_nan=False).encode("utf-8")
writer.write(struct.pack(">i", len(body)) + body)
await writer.drain()
```

## The envelope

Every body is a JSON-RPC 2.0 request or response object, using a subset of that standard. JSON-RPC 2.0 already defines a request, a reply and an error reply, and the Language Server Protocol also carries it over a byte stream, framed by a text header instead of a binary prefix. Reusing it means the bridge does not invent its own shapes.

The subset:

- Every request has an `id`. JSON-RPC notifications, which have no `id` and get no reply, are not used.
- Batches, which are arrays of requests in one body, are not used. A body is always one object.

### Request

| Field | Type | Rule |
|---|---|---|
| `jsonrpc` | string | Always `"2.0"` |
| `id` | integer | Chosen by the adapter, from 0 to 2,147,483,647, so it fits a Java `int`. The adapter counts up from 0 on each connection and never reuses an `id` on that connection |
| `method` | string | The message name, such as the names under [Messages](#messages) |
| `params` | object | The message's arguments. Leave it out when the message takes none |

```json
{"jsonrpc": "2.0", "id": 7, "method": "example", "params": {"count": 3}}
```

### Reply

| Field | Type | Rule |
|---|---|---|
| `jsonrpc` | string | Always `"2.0"` |
| `id` | integer or null | The `id` of the request this answers. It is `null` only when the plugin could not read the request's `id` |
| `result` | any JSON value | Present when the request succeeded. Each message's section gives its shape |
| `error` | object | Present when the request failed. See [Error reply](#error-reply) |

A reply has exactly one of `result` and `error`, never both.

```json
{"jsonrpc": "2.0", "id": 7, "result": {"done": true}}
```

### Error reply

An error reply means the plugin did not carry out the request. Its `error` object has these fields:

| Field | Type | Rule |
|---|---|---|
| `code` | integer | What kind of error. See the table below |
| `message` | string | One sentence, in plain English, saying what went wrong. This is the reason a person or agent reads |
| `data` | any JSON value | Optional. Details a message's section defines, such as which parameter was wrong |

```json
{"jsonrpc": "2.0", "id": 8, "error": {"code": -32602, "message": "count must be at least 1, got -1."}}
```

The codes from JSON-RPC 2.0 that the bridge uses:

| Code | Name | When |
|---|---|---|
| `-32700` | Parse error | The body is not valid UTF-8 or not valid JSON |
| `-32600` | Invalid request | The body is JSON but not a valid request, or the frame's prefix is out of range |
| `-32601` | Method not found | The plugin has no message with that `method` name |
| `-32602` | Invalid params | `params` is missing a field, has a field of the wrong type, or has a value out of range |
| `-32603` | Internal error | The plugin failed while running a valid request |

JSON-RPC 2.0 leaves the codes from `-32000` to `-32099` for the server to define. Bridge-specific errors take codes from that range, and each one is listed here when a message first needs it.

| Code | Name | When | Added by |
|---|---|---|---|
| `-32000` | No game | The request needs a loaded map, and none is loaded | [step](#step) |
| `-32001` | Map ended | The map ended, or another one loaded, while the request ran | [step](#step) |

An error reply is for a request the plugin could not run. A game action the game itself turns down under its normal rules is a different thing: the request ran, and the game said no. A message whose action the game can turn down says in its section how its `result` reports that.

## Binary parts

This version sends no binary data. Every body is JSON.

The bridge plans an optional map grid, a packed array of floor, ore and wall for each tile. It fits the framing as it stands: the grid goes inside the JSON body as a base64 string. That costs a third more bytes than the raw array and needs no change to either end's frame reader.

This version rules out raw binary frames. The [Framing](#framing) rules say every body is one JSON value, and the [Connection](#connection) rules say the plugin sends one reply per request. Sending the grid as raw frames after a reply would change both rules, so it would be a new version of this page and of both ends.

The grid's layers and encoding are not settled. When they are, they get their own section here.

## Messages

Each message gets a section below, added with the code that handles it. A section gives the `method` name, its `params`, the shape of its `result`, and any bridge-specific error codes it adds.

### hello

Asks the plugin which protocol version it speaks and which Mindustry version it runs on. The adapter sends it first on a new connection, to check that both ends speak the same version before it sends anything else. It reads no game state, so it works before a map is loaded.

`method`: `"hello"`

`params`: none. Leave it out, or send an empty object. Any member in it gets a `-32602` error reply.

`result`:

| Field | Type | Rule |
|---|---|---|
| `protocol_version` | integer | The version of this page the plugin speaks. This page is version `1` |
| `mindustry_version` | string | The Mindustry build the server runs, without the leading `v`, such as `"160.8"` |

```json
{"jsonrpc": "2.0", "id": 0, "method": "hello"}
```

```json
{"jsonrpc": "2.0", "id": 0, "result": {"protocol_version": 1, "mindustry_version": "160.8"}}
```

`hello` adds no bridge-specific error codes.

### step

Runs the game for a set number of ticks, then pauses it again, and replies with the game's tick count.

The plugin keeps the game paused from the moment a map loads. Only a `step` unpauses it, for exactly the ticks it asks for. A tick is always exactly 1/60 of a second of game time, however long it takes on the wall clock. While a step runs, the server does not wait between frames, so the ticks run as fast as the machine allows. The plugin also pauses the game again if anything else unpauses it, such as the server's `pause off` command.

`method`: `"step"`

`params`:

| Field | Type | Rule |
|---|---|---|
| `ticks` | integer | How many ticks to run, from 1 to 1,000,000. It must be written as an integer, with no fraction or exponent |

Any other member in `params` gets a `-32602` error reply, and so does a missing, out-of-range or non-integer `ticks`. The reply's message says which rule the value broke. A refused step runs no ticks.

`result`:

| Field | Type | Rule |
|---|---|---|
| `tick` | integer | The map's game time after the step, in whole ticks, rounded down. A map starts at tick 0, so on a map the plugin has run from the start this is the number of ticks run on it so far |

```json
{"jsonrpc": "2.0", "id": 3, "method": "step", "params": {"ticks": 120}}
```

```json
{"jsonrpc": "2.0", "id": 3, "result": {"tick": 240}}
```

```json
{"jsonrpc": "2.0", "id": 4, "error": {"code": -32602, "message": "ticks must be at least 1, got 0."}}
```

The reply comes once every tick has run. Until then, the plugin serves no later request, on any connection, so a request sent during a step sees the game as the step left it. A step of 1,000,000 ticks can take many seconds, so an adapter that sends a long step needs a read timeout to match. Nothing cancels a step once it starts, and closing the connection does not stop it.

`step` adds two bridge-specific error codes:

- `-32000`, no game: no map is loaded, so there is nothing to step. No ticks run.
- `-32001`, map ended: the map ended, or another map loaded, before every tick had run. The message says how many ticks ran. The step stops there. If a map is still loaded, the game is paused. If none is, the next `step` gets `-32000`.
