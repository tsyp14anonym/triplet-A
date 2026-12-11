# Kafka data streams: topics, permissions, rate

The twin publishes its live data on Kafka by itself, from the moment the city answers (`twin.conf` `[streams]`). The other layers only consume.

| Setting | Where | Meaning |
|---|---|---|
| `enabled` | `[streams]` | `auto`: on with the real layers (the broker), off with `--mock`; `yes` / `no` |
| `topic_prefix` | `[streams]` | topic address = prefix + tool name, e.g. `twin.stream.read_city` |
| `default_rate_hz`, `max_rate_hz` | `[streams]` | readings (messages) per second when a stream does not say; the most one may ask for (50) |
| `auto = tool[@rate][>topic]` | `[streams]` | the streams started with the city. `read_sector` and `read_parking_lot` start one per sector / car park, on one topic, keyed `read_sector:D` |
| `[stream:<name>]` | `twin.conf` | one more stream with its own `tool`, `arguments` (JSON), `topic`, `rate_hz` |

Message (JSON, key `tool` or `tool:id`): `{"source","tool","timestamp","stream","seq","rate_hz","arguments","data"}`; `data` is exactly what the tool returns.

## While the city runs (MCP tools and the MCP terminal)

- `start_stream(tool, arguments?, topic?, rate_hz?, duration_s?, name?)`, `stop_stream(name | all)`, `list_streams()`
- any live data tool (`read_sensor`, `read_city`, `read_sector` ...) takes `publish_to=<topic or "auto">` and `rate_hz`: the call starts a stream and returns it at once
- `rate_hz` (readings per second) is also accepted by every streaming tool and `watch_sensor` as the other way to say `interval_s` (up to 10 per second to a client, 50 to Kafka)
- `{tool}`, `{id}`, `{sector}`, `{family}` in a topic are filled from the call

`list_streams` shows the requested and the achieved rate (a slow answer from the city lowers it: missed slots are skipped, never sent in a burst), messages sent, delivered, failed, and the last error.
In the terminal, `streams` is a shortcut. Streams the gateway started are listed there with owner `gateway`; change them in `twin.conf`.

## Broker permissions

The Guardian's cluster creates no topic by itself and gives the `twin` user Write on `telemetry-ingest` only. `layers.py docker-up` therefore creates the configured `twin.stream.*` topics
(3 partitions, 8 MB messages) and grants `twin` Write/Describe and `brain`, `guardian` Read/Describe on that prefix (prefixed ACLs) after the Guardian's own `kafka-init`. For a hosted broker do the same
(`kafka-acls.sh --add --allow-principal User:twin --operation Write --operation Describe --topic twin.stream. --resource-pattern-type prefixed`, and Read for each consumer). Another layer's user needs Read on the prefix.
A stream whose topic is refused keeps running and shows the broker's error in `list_streams` and on the timeline.

`telemetry-ingest` and `telemetry-confirmation` (the Guardian's signed contract) can never be a stream topic.
Streams go straight to Kafka: they are not filtered by the gateway's per-partner view (`[partner:brain] sees`), so give a layer Read only on the topics it may see.
