"""One command, one incident on the running city: `docker compose run --rm trigger rear_end`."""

import sys

sys.path.insert(0, "/city/twin/src/tools/mcp")
from mcp_https import McpHttpsClient, client_context  # noqa: E402

KEYS = "/city/twin/keys/"
operator = McpHttpsClient("https://127.0.0.1:8740/mcp", client_context(KEYS + "twin-operator.cert.pem", KEYS + "twin-operator.key.pem", [KEYS + "triplet-ca.cert.pem"], "1.3"), "operator")
answer = operator.call_tool("trigger_incident", {"kind": sys.argv[1] if len(sys.argv) > 1 else "rear_end"}, None)
print(answer.get("applied") or answer.get("error") or answer)
