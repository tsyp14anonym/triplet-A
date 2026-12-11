#!/usr/bin/env bash
# Test Book scenario J1, on a city already started by twin/run_control_room.sh: raises one collision; the Twin writes its run log in logs/.
set -euo pipefail
cd "$(dirname "$0")/../../twin"
python=.runtime/venv/bin/python
[ -x "$python" ] || python=.runtime/python/bin/python
[ -x "$python" ] || { echo "start the city first: ./twin/run_control_room.sh" >&2; exit 1; }
exec "$python" - <<'PY'
import sys
sys.path.insert(0, "src/tools/mcp")
from mcp_https import McpHttpsClient, client_context

k = "keys/"
operator = McpHttpsClient("https://127.0.0.1:8740/mcp", client_context(k + "twin-operator.cert.pem", k + "twin-operator.key.pem", [k + "triplet-ca.cert.pem"], "1.3"), "operator")
answer = operator.call_tool("trigger_incident", {"kind": "rear_end", "label": "J1 an unjudged emergency call"}, None)
print(answer.get("applied") or answer.get("error") or answer)
PY
