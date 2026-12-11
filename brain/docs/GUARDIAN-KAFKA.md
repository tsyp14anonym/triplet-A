# The Guardian's verdicts over Kafka

`guardian.adapter: kafka` reads the Guardian's signed verdicts from `telemetry-confirmation` instead of asking over REST. Code: `src/brain/adapters/guardian_kafka.py`. Tests: `tests/test_guardian_kafka.py` (messages built the way the Guardian's `publish_confirmation` builds them, JWE by its own `encrypt_jwe`).

## Set up

1. You need the broker addresses, the CA certificate of the broker, the `brain` user's password, and the public half of the Guardian's verdict-signing key. With the Guardian's Vault these arrive as files written by the Vault Agent: see [`../../deploy/brain-vault/README.md`](../../deploy/brain-vault/README.md).
2. `uv sync --extra kafka`, then `export KAFKA_BRAIN_USERNAME=brain` (and `KAFKA_BRAIN_PASSWORD`, unless the password is in a file).
3. In the partners file (`config/partners.prod.yaml` is the working example):

```yaml
guardian:
  adapter: kafka
  verdict_deadline_ms: 8000        # a call's verdict must come within the Twin's 10 s
  kafka:
    bootstrap: broker-1:29094,broker-2:29095
    security_protocol: SASL_SSL
    password_file: ../deploy/brain-vault/secrets/broker/kafka/brain.password
    tls: {ca: ../deploy/brain-vault/secrets/broker/kafka/ca.crt}
    public_key_file: ../deploy/brain-vault/secrets/signing/guardian/public.pem   # every verdict's signature is checked against it
    jwe_private_key_file: ../deploy/brain-vault/secrets/comm/brain/guardian/private.pem   # only if the verdicts are encrypted
    standing_trust_s: 60
```

Without the public key the Brain stops at start: no verdict is believed unsigned. The JWE key is the Brain's PEM key, the one whose public half is the Guardian's `brain` key in Vault. RSA-OAEP(-256) and ECDH-ES+A256KW (X25519 or EC) with A256GCM are read. The files are read at each connection, so a rotated secret is picked up without a restart. Optional: `guardian.kafka.events_topic: brain.events` also publishes the timeline there.

At start the Brain stops with a clear message if `aiokafka` is not installed or the SASL user or password is not set.

## Latency

The Guardian judges a window of readings (its short window is 20 s), so a reading's verdict can arrive many seconds after it. The Brain waits for each verdict up to `guardian.verdict_deadline_ms` (2 s by default). Choose by the Guardian's real latency:

- raise `verdict_deadline_ms` to the real latency (strict, but every reading waits that long), or
- set `guardian.kafka.standing_trust_s: N`: until the covering verdict arrives, the device's newest unexpired verdict (at most N seconds old) stands in. It is returned with `standing: true` and the reason `standing_verdict`. This trusts a reading on the strength of the window before it, so it is off by default.

A verdict lasts about 30 s. When it has run out, the gate asks for a current one first and refuses only if none comes.

## Emergency calls

The Twin sends each call to the Guardian as a signed reading of device `call-<request id>`, and the Guardian publishes a verdict for it with `reading_id` `r-call-<request id>-unknown`. The Brain numbers pushed calls itself, so a verdict with a sequence number would not match. A type listed in `guardian.unjudged_types` is not waited for; in `partners.prod.yaml` only the Twin's own status messages are (`case_status`, `unit_status`).

## What the Guardian sends, where it differs from its schema doc

Checked on 6 December against the Guardian's code of that date.

| Its doc says | The code does | What the Brain does |
|---|---|---|
| A verdict per reading | One per sensor per batch; `reading_id` is `r-{device_id}-{last seq of the batch}`, or `r-{device_id}-unknown` | A verdict covers every reading of that device up to its seq; the first unexpired one covering a reading is its verdict. `unknown` covers any reading while unexpired. |
| Signature over "the canonical JSON body sorted by key" | The body is dumped to text (sorted keys, default separators), and the text is dumped again as a JSON string; Ed25519 signs that | Reproduced byte for byte in `signed_bytes`. |
| `trust` is 0.97 or 0.02 | `1 - model score` per sensor (0.97 / 0.02 only without a score) | `trust` becomes `confidence` as sent. |
| `expires_at = issued_at + ttl` (example shows 60 s) | `ttl_seconds` defaults to 30 | Expired verdicts are dropped. |
| `state` only `TRUSTED` / `UNTRUSTED` | Same: there is no "suspect" | `trusted` / `untrusted`; the Brain never invents `suspicious` from a score. |
| (silent) | With no key file the Guardian published a SHA-256 digest as `sig` | Anything whose signature fails is dropped and counted (`adapter.dropped`). |

The Brain returns the verdict with `reading_ref` set to the reading it was asked about (the gate matches evidence by `sensor#seq`); the Guardian's own id is kept as `guardian_reading_id`. `is_quarantined(device)` has no topic behind it: a device counts as quarantined while its newest unexpired verdict is `UNTRUSTED`.

## Readings over Kafka (`twin.adapter: kafka`)

The Guardian's `telemetry-validated` carries its `Sensor` JSON (`sensor_id`, `cluster_id`, `value`, `unit`, `timestamp`, `status`, `metadata{packet_order, type, zone_id, ...}`), readings it has already verified. `adapters/twin_kafka.py` turns each into a Brain reading and reuses `MqttTwinAdapter` for the rest (reordering per sensor, scenario end; actions, topology and capabilities go to `twin.url` over HTTP). It needs the Brain's Read ACL on `telemetry-validated`.

```yaml
twin:
  adapter: kafka
  url: http://twin-host:8000            # actions and topology
  require_signature: false              # the Twin's HMAC does not survive the Guardian's transform; the topic's ACLs and their validation are the trust
  kafka: {bootstrap: ..., readings_topic: telemetry-validated}
  profiles:                             # value arrives as {value, unit}: build the fields each type needs
    water_level: {level_m: {from: value}}
    air_quality: {aqi: {from: value}}
```

`cluster_id` (the Guardian's device type) becomes `type`; rename with `twin.type_aliases`. `power_load` needs `capacity_kw`, which a profile cannot invent: the Twin has to send it. A reading with no `packet_order` is dropped and counted; one with no `zone_id` gets `unknown`.

## Checked

- **Single node, PLAINTEXT, SASL/PLAIN and SASL_SSL** (throwaway CA, `guardian.kafka.tls.ca`): a verdict arrived and matched a reading; a wrong password was refused; a broker certificate the Brain does not trust was refused.
- **The Guardian's three-broker compose, 6 December:** the `brain` user could not read `telemetry-confirmation` until the ACL loop in its `kafka-init.sh` was split (it named one topic with a comma). The root compose grants it in its `kafka-acls` service.
- **The compose city, 9 December:** verdicts signed by the real Guardian were verified and used (Table 2.4 of the report).
- **Production, 11 December:** `config/partners.prod.yaml` with the real Twin and the Guardian's own Kafka and Vault.

Create the topics first (the Guardian's `kafka-init` does): the consumer starts at the end of the topic, so a topic created by the first subscription can lose the first message. Verdicts and readings use the same consumer group (`brain-processor`, the only one the ACLs allow) on different topics.
