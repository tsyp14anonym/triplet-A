"""The twin's link to the real Guardian: Kafka for readings and verdicts, a plain MCP endpoint for keys, the device list and containment.

Started by the gateway when the real layers run (twin_gateway.py --layers real). Everything it needs is in twin.conf ([kafka], [guardian_mcp],
[guardian_feed], [guardian_ranges]).
"""
from __future__ import annotations

import configparser
import threading
import time
from pathlib import Path
from typing import Any, Callable

import guardian_conf
from guardian_feed import Feed
from guardian_kafka import KafkaLink, twin_vault

KafkaSecurity = twin_vault.KafkaSecurity
from guardian_mcp import GuardianMcpServer, Tools

CHECK_S = 3.0


class GuardianLink:
    def __init__(self, config_path: Path, parser: configparser.ConfigParser, sim_request: Callable[..., Any], emit: Callable[..., Any], push_status: Callable[[], None],
                 stop: threading.Event, layers: str = "real") -> None:
        self.layers = layers
        self.conf = guardian_conf.read(parser, config_path.resolve().parent)
        self.security = KafkaSecurity.from_conf(config_path, layers)
        self.sim_request = sim_request
        self.emit = emit
        self.push_status = push_status
        self.stop = stop
        self.feed = Feed(self.conf.feed)
        self.kafka: KafkaLink | None = None
        self.mcp: GuardianMcpServer | None = None
        self.healthy = False
        self.detail = "starting"

    def problems(self) -> list[str]:
        return guardian_conf.problems(self.conf, self.layers, vault_active=self.security.vault_active)

    def active(self) -> bool:
        return self.conf.kafka.active(self.layers)

    @property
    def url(self) -> str:
        return f"kafka://{self.conf.kafka.bootstrap}"

    def read_city(self) -> list[dict]:
        return self.sim_request("read_all", {}).get("devices", [])

    def start(self) -> None:
        threading.Thread(target=self._boot, name="guardian-link", daemon=True).start()

    def _boot(self) -> None:
        while not self.stop.is_set():                       # the registry first: the Guardian's metadata synchronizer reads it as soon as the endpoint answers
            try:
                self.feed.update(self.read_city())
                break
            except Exception as error:
                self.detail = f"waiting for the city ({str(error)[:60]})"
                self.stop.wait(1.0)
        if self.stop.is_set():
            return
        if self.conf.mcp.active(self.layers):
            self.mcp = GuardianMcpServer(self.conf.mcp, Tools(self.feed, self.emit))
            addresses = self.mcp.start()
            if addresses:
                self.emit("twin", "guardian", "link", f"The Guardian's MCP endpoint is listening at {', '.join(a + self.conf.mcp.sse_path for a in addresses)} (SSE) and {self.conf.mcp.http_path} (Streamable HTTP): "
                          f"{len(self.mcp.protocol.tools.table)} tools for key lookup, the device list and containment, {len(self.feed.devices)} devices",
                          payload={"addresses": addresses, "devices": len(self.feed.devices), "tools": list(self.mcp.protocol.tools.table)})
            for skipped in self.mcp.skipped:
                self.emit("twin", "guardian", "link", f"The Guardian's MCP endpoint could not listen on {skipped}")
        self.kafka = KafkaLink(self.conf.kafka, self.feed, self.read_city, self.emit, self.stop, self.conf.feed.interval_s, security=self.security)
        self.kafka.start()
        if self.security.vault_active:
            sealed = self.security.recipient("telemetry")
            self.emit("twin", "guardian", "link", f"Kafka: publishing signed readings to {self.conf.kafka.ingest_topic} every {self.conf.feed.interval_s:g} s over SASL_SSL with the broker user and "
                      f"authority from Vault" + (f", each one encrypted for the {sealed} (JWE)" if sealed else ", not encrypted ([encryption] telemetry = none)"),
                      payload=self.security.describe())
        else:
            self.emit("twin", "guardian", "link", f"Kafka: publishing signed readings to {self.conf.kafka.ingest_topic} on {self.conf.kafka.bootstrap} as '{self.conf.kafka.username}' "
                      f"every {self.conf.feed.interval_s:g} s ({self.conf.kafka.security_protocol}/{self.conf.kafka.sasl_mechanism})")
        while not self.stop.wait(CHECK_S):
            healthy, detail = self.kafka.status()
            if (healthy, detail) != (self.healthy, self.detail):
                changed = healthy != self.healthy
                self.healthy, self.detail = healthy, detail
                if changed:
                    self.emit("twin", "guardian", "link", f"The Guardian link is {'up' if healthy else 'down'}: {detail}")
                self.push_status()

    def status(self) -> dict:
        return {"identity": "guardian", "url": self.url, "healthy": self.healthy, "detail": self.detail, "standin": False, "transport": "kafka"}
