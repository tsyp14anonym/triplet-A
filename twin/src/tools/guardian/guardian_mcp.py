"""The twin's MCP endpoint for the Guardian: the few tools its code calls, on a plain-HTTP listener.

Why a second listener: the Guardian's MCP clients (a stock `fastmcp` and `mcp` client, in guardian_layer/.../mcp_client) cannot present a
client certificate or a token, so they cannot use the twin's mutual-TLS endpoint. This one offers only what the Guardian needs, nothing else:
the key lookup its signature check uses, the device list its metadata synchronizer publishes, and the containment calls its action taker
makes (isolate, quarantine, reinstate, release, rollback). It is bound to the addresses named in twin.conf [guardian_mcp] listen
(loopback, and the Docker bridge for containers). The City Brain keeps using the mutual-TLS endpoint.

Transports (standard MCP, standard library only):
  * SSE:               GET <sse_path> opens the stream and announces POST /messages/?session_id=...; answers come back on the stream.
  * Streamable HTTP:   POST <http_path>, one JSON-RPC message per request, JSON answer.
Answers carry both `content` (text blocks; a list gives one block per element) and `structuredContent`, like the Guardian's own mock twin.
"""
from __future__ import annotations

import json
import queue
import secrets
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

import guardian_conf
from guardian_feed import Feed

PROTOCOL = "2025-06-18"
SERVER = {"name": "City Ground Zero twin (Guardian endpoint)", "version": "1.0"}
OBJECT = {"type": "object", "additionalProperties": True}


def _wrapped(schema: dict, nullable: bool = False) -> dict:
    return {"type": "object", "properties": {"result": {"anyOf": [schema, {"type": "null"}]} if nullable else schema}, "required": ["result"], "x-fastmcp-wrap-result": True}


def _device_arg(extra: str = "device_id") -> dict:
    return {"type": "object", "properties": {extra: {"type": "string"}}, "required": [extra]}


class Tools:
    """The tools, over the feed. `emit` puts containment and errors on the twin's timeline."""

    ACTIONS = ("isolate_device", "quarantine_device", "reinstate_device", "release_device", "rollback_reading")
    NAMES: tuple[str, ...] = ()
    SPECS: dict[str, tuple] = {}

    def __init__(self, feed: Feed, emit: Callable[..., Any], on_contain: Callable[[str, str], None] | None = None) -> None:
        self.feed = feed
        self.emit = emit
        self.on_contain = on_contain
        self.calls = 0
        self.table: dict[str, tuple[str, dict, dict, Callable[[dict], Any]]] = {
            "list_devices": ("The devices the twin sends to the Guardian, with their place and physical range; one zone (sector letter) or all.",
                             {"type": "object", "properties": {"zone_id": {"type": ["string", "null"], "default": None}}},
                             _wrapped({"type": "array", "items": OBJECT}), lambda a: self.feed.list_devices(a.get("zone_id") or None)),
            "get_device_key": ("The Ed25519 public key (base64, raw 32 bytes) a device signs its readings with; null for an unknown device.",
                               _device_arg(), _wrapped({"type": "string"}, nullable=True), lambda a: self.feed.public_key(str(a.get("device_id", "")))),
            "get_device_state": ("The latest value, sequence number and containment status of one device.", _device_arg(), _wrapped(OBJECT, nullable=True),
                                 lambda a: self.feed.device_state(str(a.get("device_id", "")))),
            "get_city_state": ("The zones with their devices and latest values.", {"type": "object", "properties": {}}, OBJECT, lambda a: self.feed.city_state()),
            "get_reading": ("One recently sent reading by its reading_id.", _device_arg("reading_id"), _wrapped(OBJECT, nullable=True),
                            lambda a: self.feed.reading(str(a.get("reading_id", "")))),
            "get_readings": ("Recently sent readings, optionally of one device, since a time.",
                             {"type": "object", "properties": {"device_id": {"type": ["string", "null"], "default": None}, "since_ts": {"type": ["string", "null"], "default": None},
                                                               "limit": {"type": "integer", "default": 50}}}, _wrapped({"type": "array", "items": OBJECT}),
                             lambda a: self.feed.readings(a.get("device_id") or None, a.get("since_ts") or None, int(a.get("limit", 50) or 50))),
            "isolate_device": ("Isolate a suspect device: its readings are marked 'isolated' and the Guardian drops them.", _device_arg(), OBJECT, lambda a: self._contain(a, "isolated")),
            "quarantine_device": ("Quarantine an anomalous or compromised device: its readings are marked 'quarantined'.", _device_arg(), OBJECT, lambda a: self._contain(a, "quarantined")),
            "reinstate_device": ("Put an isolated or quarantined device back to normal ('ok').", _device_arg(), OBJECT, lambda a: self._contain(a, "ok")),
            "release_device": ("Release a device from containment ('ok').", _device_arg(), OBJECT, lambda a: self._contain(a, "ok")),
            "rollback_reading": ("Flag a falsified reading in the stream history as rolled back.", _device_arg("reading_id"), OBJECT, lambda a: self._rollback(a)),
        }

    def _contain(self, arguments: dict, status: str) -> dict:
        device = str(arguments.get("device_id", ""))
        result = self.feed.contain(device, status)
        if result.get("status") == "ok":
            if self.on_contain:
                self.on_contain(device, status)
            word = {"isolated": "isolates", "quarantined": "quarantines", "ok": "releases"}[status]
            self.emit("guardian", "twin", "request", f"The Guardian {word} device {device}", payload={"device_id": device, "new_status": status})
        else:
            self.emit("guardian", "twin", "request", f"The Guardian asked to contain an unknown device {device!r}", payload=result)
        return result

    def _rollback(self, arguments: dict) -> dict:
        reading = str(arguments.get("reading_id", ""))
        result = self.feed.rollback(reading)
        self.emit("guardian", "twin", "request", f"The Guardian rolls back reading {reading}" if result.get("status") == "ok" else f"The Guardian asked to roll back an unknown reading {reading!r}", payload=result)
        return result

    def listing(self) -> list[dict]:
        return [{"name": name, "description": description, "inputSchema": schema, "outputSchema": output} for name, (description, schema, output, _) in self.table.items()]

    def call(self, name: str, arguments: dict) -> dict:
        entry = self.table.get(name)
        if entry is None:
            raise KeyError(name)
        self.calls += 1
        value = entry[3](arguments or {})
        if isinstance(value, list):
            content = [{"type": "text", "text": json.dumps(item, indent=2)} for item in value]
            structured: Any = {"result": value}
        elif isinstance(value, dict) and "result" not in entry[2].get("properties", {}):
            content, structured = [{"type": "text", "text": json.dumps(value, indent=2)}], value
        else:
            content = [{"type": "text", "text": value if isinstance(value, str) else json.dumps(value, indent=2)}] if value is not None else []
            structured = {"result": value}
        return {"content": content, "structuredContent": structured, "isError": False}


Tools.SPECS = Tools(None, lambda *a, **k: None).table  # type: ignore[arg-type]  (descriptions and schemas only; the handlers are rebuilt per feed)
Tools.NAMES = tuple(Tools.SPECS)


class Protocol:
    """JSON-RPC 2.0 for MCP."""

    def __init__(self, tools: Tools) -> None:
        self.tools = tools

    def handle(self, message: Any) -> dict | None:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or "method" not in message:
            return {"jsonrpc": "2.0", "id": (message or {}).get("id") if isinstance(message, dict) else None, "error": {"code": -32600, "message": "not a JSON-RPC 2.0 request"}}
        method, identifier, params = message["method"], message.get("id"), message.get("params") or {}
        if identifier is None:
            return None                                # a notification (notifications/initialized, cancelled ...): no answer
        try:
            if method == "initialize":
                result = {"protocolVersion": params.get("protocolVersion") or PROTOCOL, "capabilities": {"tools": {"listChanged": False}}, "serverInfo": SERVER}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self.tools.listing()}
            elif method == "tools/call":
                try:
                    result = self.tools.call(str(params.get("name", "")), params.get("arguments") or {})
                except KeyError:
                    return {"jsonrpc": "2.0", "id": identifier, "error": {"code": -32602, "message": f"unknown tool {params.get('name')!r}"}}
            elif method in ("resources/list", "prompts/list"):
                result = {method.split("/")[0]: []}
            else:
                return {"jsonrpc": "2.0", "id": identifier, "error": {"code": -32601, "message": f"unknown method {method!r}"}}
        except Exception as error:                      # a tool failed: the answer says so, the endpoint stays up
            result = {"content": [{"type": "text", "text": f"{type(error).__name__}: {error}"}], "isError": True}
        return {"jsonrpc": "2.0", "id": identifier, "result": result}


class Session:
    def __init__(self) -> None:
        self.messages: queue.Queue = queue.Queue()
        self.closed = False


class GuardianMcpServer:
    def __init__(self, conf: guardian_conf.McpConf, tools: Tools) -> None:
        self.conf = conf
        self.protocol = Protocol(tools)
        self.sessions: dict[str, Session] = {}
        self.lock = threading.Lock()
        self.servers: list[ThreadingHTTPServer] = []
        self.addresses: list[str] = []
        self.skipped: list[str] = []

    @staticmethod
    def docker_bridge() -> str:
        """The address the Docker bridge has on this machine (what `host.docker.internal` / host-gateway resolves to)."""
        try:
            out = subprocess.run(["docker", "network", "inspect", "bridge", "-f", "{{(index .IPAM.Config 0).Gateway}}"], capture_output=True, text=True, timeout=5).stdout.strip()
            return out or "172.17.0.1"
        except (OSError, subprocess.SubprocessError):
            return "172.17.0.1"

    def start(self) -> list[str]:
        owner = self
        handler = type("Handler", (_Handler,), {"owner": owner})
        for entry in self.conf.listen:
            host = self.docker_bridge() if entry == "docker" else entry
            try:
                server = ThreadingHTTPServer((host, self.conf.port), handler)
            except OSError as error:
                self.skipped.append(f"{host}:{self.conf.port} ({error.strerror or error})")
                continue
            server.daemon_threads = True
            threading.Thread(target=server.serve_forever, name=f"guardian-mcp-{host}", daemon=True).start()
            self.servers.append(server)
            self.addresses.append(f"http://{host}:{self.conf.port}")
        return self.addresses

    def stop(self) -> None:
        for session in list(self.sessions.values()):
            session.closed = True
            session.messages.put(None)
        for server in self.servers:
            server.shutdown()
            server.server_close()


class _Handler(BaseHTTPRequestHandler):
    owner: GuardianMcpServer
    protocol_version = "HTTP/1.1"
    server_version = "CityGroundZeroTwin"

    def log_message(self, *_args: Any) -> None:
        return

    def handle(self) -> None:
        try:
            super().handle()
        except (ConnectionResetError, BrokenPipeError, TimeoutError):      # a client that just disconnects is not an error
            self.close_connection = True

    # ---- helpers

    def _send(self, status: int, body: bytes = b"", content_type: str = "text/plain", extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _chunk(self, data: str) -> None:
        raw = data.encode()
        self.wfile.write(f"{len(raw):x}\r\n".encode() + raw + b"\r\n")
        self.wfile.flush()

    def _body(self) -> Any:
        length = int(self.headers.get("Content-Length") or 0)
        try:
            return json.loads(self.rfile.read(length) or b"null")
        except ValueError:
            return None

    # ---- routes

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == self.owner.conf.sse_path:
            return self._stream()
        if path in ("/health", "/"):
            return self._send(200, b'{"status": "ok"}', "application/json")
        self._send(405 if path == self.owner.conf.http_path else 404, b"")

    def do_DELETE(self) -> None:
        self._send(200, b"")

    def do_POST(self) -> None:
        url = urlsplit(self.path)
        message = self._body()
        if url.path == self.owner.conf.http_path:
            answer = self.owner.protocol.handle(message)
            if answer is None:
                return self._send(202, b"")
            return self._send(200, json.dumps(answer).encode(), "application/json")
        if url.path.rstrip("/") == "/messages":
            session = self.owner.sessions.get((parse_qs(url.query).get("session_id") or [""])[0])
            if session is None:
                return self._send(404, b"Could not find session")
            answer = self.owner.protocol.handle(message)
            if answer is not None:
                session.messages.put(answer)
            return self._send(202, b"Accepted")
        self._send(404, b"")

    def _stream(self) -> None:
        session_id = secrets.token_hex(16)
        session = Session()
        with self.owner.lock:
            self.owner.sessions[session_id] = session
        self.send_response(200)
        for name, value in (("Content-Type", "text/event-stream"), ("Cache-Control", "no-store"), ("Connection", "keep-alive"), ("Transfer-Encoding", "chunked"), ("X-Accel-Buffering", "no")):
            self.send_header(name, value)
        self.end_headers()
        try:
            self._chunk(f"event: endpoint\r\ndata: /messages/?session_id={session_id}\r\n\r\n")
            while not session.closed:
                try:
                    answer = session.messages.get(timeout=15)
                except queue.Empty:
                    self._chunk(": ping\r\n\r\n")
                    continue
                if answer is None:
                    break
                self._chunk(f"event: message\r\ndata: {json.dumps(answer)}\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with self.owner.lock:
                self.owner.sessions.pop(session_id, None)
            self.close_connection = True
