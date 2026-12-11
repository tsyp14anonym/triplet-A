#!/usr/bin/env bash
# The Digital Twin in one container, headless: SUMO traffic, the citizen planner, the city (Godot), the partner gateway and the web
# dashboard, started in the order twin/run_control_room.sh starts them. If any of them stops, the container stops and is restarted.
# The Guardian is not here: the gateway publishes to its Kafka and reads its keys from its Vault (the settings below, as brain/scripts/with_twin.sh --prod makes them).
set -euo pipefail
cd /city/twin
src=/city/twin/src
free() { python -c 'import socket,sys; s=socket.socket(type=socket.SOCK_DGRAM if sys.argv[1]=="udp" else socket.SOCK_STREAM); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])' "$1"; }
export CITY_LAYERS=real PYTHONUNBUFFERED=1
keys=/city/twin/keys
[ -f "$keys/city-brain.cert.pem" ] || python $src/tools/mcp/make_keys.py --dir "$keys" --identity city-twin --identity city-brain --identity guardian --identity twin-operator
conf=/city/twin/twin.conf
[ -f "$conf.orig" ] || cp "$conf" "$conf.orig"
sed -e "/^\[kafka\]/,/^\[vault\]/ s#^guardian_public_key = .*#guardian_public_key = /vault/brain/signing/guardian/public.pem#" \
    -e "/^\[vault\]/,/^\[encryption\]/ { s#^role_id_file = .*#role_id_file = /vault/twin/auth/twin-app.role_id#; s#^secret_id_file = .*#secret_id_file = /vault/twin/auth/twin-app.secret_id#; s#^secrets_dir = .*#secrets_dir = /vault/twin/secrets#; s#^agent_name = .*#agent_name = twin-vault-agent# }" \
    -e "/^\[streams\]/,/^\[kafka_client\]/ s#^enabled = .*#enabled = no#" "$conf.orig" >"$conf"
# shortcut: the password is a dummy, as in with_twin.sh: the gateway's start-up check wants a password file even with Vault, whose password then replaces it.
export CITY_KAFKA_BOOTSTRAP="$(sed -n 's/^    bootstrap: *//p' /city/partners.prod.yaml)" CITY_KAFKA_PASSWORD=unused-vault-supplies-it CITY_TWIN_CONF="$conf"
export CITY_BRIDGE_CALLS=0  # the Twin sends each call to the Guardian itself since 10 December (twin_gateway.py)
export CITY_SUMO_UDP_PORT=$(free udp) CITY_SUMO_CONTROL_PORT=$(free udp) CITY_NPC_PLANNER_PORT=$(free tcp) CITY_SIM_API_PORT=$(free tcp)
export CITY_SIM_API_READY_FILE=/tmp/api_ready
rm -f "$CITY_SIM_API_READY_FILE" /tmp/sumo_ready

wait_for() { for _ in $(seq 1 360); do [ -s "$1" ] || [ -f "$1" ] && return 0; sleep 1; done; echo "$2 did not start" >&2; exit 1; }

python -u /city/signal_control.py --rate 15 --port "$CITY_SUMO_UDP_PORT" --control-port "$CITY_SUMO_CONTROL_PORT" --ready-file /tmp/sumo_ready &
python -u $src/scripts/npc_ai_bridge.py --port "$CITY_NPC_PLANNER_PORT" &
godot --headless --path $src --scene res://scenes/ControlRoom.tscn &
export CITY_GODOT_PID=$!
wait_for /tmp/sumo_ready "SUMO"
wait_for "$CITY_SIM_API_READY_FILE" "the city"
export CITY_SIM_API_PORT=$(cat "$CITY_SIM_API_READY_FILE")
python -u /city/calls_to_guardian.py --config /city/twin/twin.conf --layers real &
python -u $src/tools/dashboard/dashboard_server.py --port 8870 &
echo "the Twin is up: dashboard http://127.0.0.1:8870/"
wait -n
exit 1
