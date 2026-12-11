"""The Twin's gateway with the Brain's signal control, and, when CITY_BRIDGE_CALLS is not 0, also sending each emergency call to the Guardian: signed like a device reading, on `telemetry-ingest`.

The Twin sent its calls only to the Brain until 10 December, so the Guardian had nothing to judge and the Brain's gate held every one (INTEGRATION.md).
Run by deploy/city/twin.sh in place of twin_gateway.py; the Twin team's files are not changed. The key for a call's signature is answered
by the same `get_device_key` the Guardian asks for a sensor, and only for a call that was raised. Drop this once the Twin does it.
"""

import datetime
import json
import os
import sys


def message(feed, call_id: str, location: dict | None) -> dict:
    """One call as the Guardian's stream job takes a reading, signed with the key of the device `call-<request id>`."""
    device = f"call-{call_id}"
    lat, lon = feed.position(location or {})
    body = {"device_id": device, "device_type": "emergency_call", "reading_id": f"r-{device}-1", "value": 1.0, "unit": "call",
            "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"), "seq": 1, "location": {"lat": lat, "lon": lon}}
    return {**body, "sig": feed.keys.sign(device, body)}


def install(gateway_class, feed_class, producer_for) -> None:
    report, public_key = gateway_class._report, feed_class.public_key
    raised: set[str] = set()
    producers: list = []

    def _report(self, incident, requests):
        link = self.guardian_link
        if link is not None and requests:
            try:  # the Guardian first: the Brain starts waiting for the verdict as soon as it is told
                if not producers:
                    producers.append(producer_for(link))
                producer = producers[0]
                for request in requests:
                    body = message(link.feed, str(request["id"]), request.get("location"))
                    raised.add(body["device_id"])
                    producer.produce(link.conf.kafka.ingest_topic, key=body["device_id"], value=json.dumps(body))
                producer.poll(0)  # sent in the background: waiting here would delay the report to the Brain
            except Exception as error:  # noqa: BLE001 - the Brain is told either way; without a verdict it holds the call
                print(f"calls_to_guardian: the Guardian was not told: {type(error).__name__}: {error}", file=sys.stderr, flush=True)
        return report(self, incident, requests)

    def key(self, device_id: str):
        return self.keys.public_b64(device_id) if device_id in raised else public_key(self, device_id)

    gateway_class._report, feed_class.public_key = _report, key


if __name__ == "__main__":
    sys.path.insert(0, "/city/twin/src/tools/mcp")
    import twin_gateway  # also puts the guardian tools on the path
    from confluent_kafka import Producer
    from guardian_feed import Feed
    from signal_control import install_gateway

    install_gateway(twin_gateway.Gateway, twin_gateway.GatewayServer, twin_gateway.Tool)

    if os.environ.get("CITY_BRIDGE_CALLS", "1") != "0":  # the Twin sends the calls itself now: both would publish each one twice
        install(twin_gateway.Gateway, Feed, lambda link: Producer({**link.conf.kafka.librdkafka(), "client.id": "city-twin-calls", "acks": "all", "linger.ms": "0"}))
    sys.exit(twin_gateway.main())
