from typing import Any

from brain.adapters.guardian_kafka import AioKafkaTransport, KafkaEventSink, KafkaGuardianAdapter, check_kafka, load_jwe_private_keys, load_public_key
from brain.adapters.guardian_rest import RestGuardianAdapter
from brain.adapters.guardian_v1 import GuardianGateway, GuardianV1Adapter
from brain.adapters.tls import twin_target
from brain.adapters.twin_city import CityTwinAdapter
from brain.adapters.twin_http import HttpTwinAdapter
from brain.adapters.twin_kafka import CityKafkaTwinAdapter, KafkaTwinAdapter
from brain.adapters.twin_mcp import McpTwinAdapter
from brain.adapters.twin_mqtt import MqttTwinAdapter


def open_twin(config: Any, stop_when_done: bool = False, state: Any = None, emit: Any = None) -> McpTwinAdapter:
    """The Twin adapter `twin.adapter` names (`mcp`, `http`, `mqtt`, `kafka` or `city`), pointed at `twin.url`, with the TLS settings if any.
    `state` (the Brain's StateFile) is where the city adapter keeps each pushed call before acknowledging it; `emit` (the timeline's) is how
    the city adapter with Kafka readings says that the broker went away."""
    if config.adapter == "city" and config.city.readings == "kafka":
        check_kafka(config.kafka)
        twin = CityKafkaTwinAdapter(twin_target(config.url, config.tls), config.kafka, config.poll_interval_ms, stop_when_done, config.city, config.tls, state)
        twin.emit = emit
        return twin
    if config.adapter == "city":
        twin = CityTwinAdapter(twin_target(config.url, config.tls), config.poll_interval_ms, stop_when_done, config.city, config.tls, state)
        twin.emit = emit
        return twin
    if config.adapter == "kafka":
        check_kafka(config.kafka)
        return KafkaTwinAdapter(config.url, config.kafka, config.poll_interval_ms, stop_when_done, config.tls)
    if config.adapter == "mqtt":
        return MqttTwinAdapter(config.url, config.mqtt, config.poll_interval_ms, stop_when_done, config.tls)
    if config.adapter == "http":
        return HttpTwinAdapter(config.url, config.poll_interval_ms, stop_when_done, config.tls)
    return McpTwinAdapter(twin_target(config.url, config.tls), config.poll_interval_ms, stop_when_done)


def open_guardian(config: Any, client: Any) -> RestGuardianAdapter | GuardianV1Adapter | KafkaGuardianAdapter:
    """The Guardian adapter `guardian.adapter` names (`rest` or `v1`), on an already open client. A v1 Guardian's verdicts are checked against its signing
    key; if that key is named but not set the Brain stops here rather than trust unsigned verdicts."""
    if config.adapter == "kafka":
        kafka = config.kafka
        if not kafka.public_key_file:
            raise SystemExit("error: guardian.kafka.public_key_file is not set, so the Guardian's verdicts cannot be checked")
        check_kafka(kafka)
        key_file = kafka.jwe_private_key_file
        if key_file and not load_jwe_private_keys(key_file):
            raise SystemExit(f"error: guardian.kafka.jwe_private_key_file {key_file} is missing or empty")
        jwe_key = (lambda: load_jwe_private_keys(key_file)) if key_file else None
        return KafkaGuardianAdapter(load_public_key(kafka.public_key_file), lambda: AioKafkaTransport(kafka), jwe_key=jwe_key, keep=kafka.keep_per_device,
                                    standing_trust_s=kafka.standing_trust_s)
    if config.adapter != "v1":
        return RestGuardianAdapter("", client)
    from brain.config import secret

    key = secret(config.hmac_secret_env) if config.hmac_secret_env else None
    if config.hmac_secret_env and key is None:
        raise SystemExit(f"error: {config.hmac_secret_env} is not set, so the Guardian's verdicts cannot be checked (set it, or set guardian.hmac_secret_env: null for a trial)")
    return GuardianV1Adapter("", client, api_key=secret(config.api_key_env), hmac_secret=key, dispatcher_id=config.dispatcher_id)


def with_gateway(twin: Any, guardian: Any, config: Any) -> Any:
    """For a v1 Guardian that audits actuator calls: the Twin as the gate sees it. Anything else leaves the Twin as it is."""
    return GuardianGateway(twin, guardian) if config.adapter == "v1" and config.gateway else twin


def open_event_sink(config: Any) -> KafkaEventSink | None:
    """A timeline sink publishing to Kafka when `guardian.kafka.events_topic` is set, otherwise None."""
    if not config.kafka.events_topic:
        return None
    check_kafka(config.kafka)
    return KafkaEventSink(config.kafka)


__all__ = ["CityKafkaTwinAdapter", "CityTwinAdapter", "GuardianGateway", "KafkaEventSink", "KafkaGuardianAdapter", "open_event_sink", "GuardianV1Adapter", "HttpTwinAdapter", "KafkaTwinAdapter", "McpTwinAdapter", "MqttTwinAdapter", "RestGuardianAdapter", "open_guardian", "open_twin", "with_gateway"]
