#!/usr/bin/env bash
# The Brain on the real City Ground Zero twin, in one terminal:
#   scripts/with_twin.sh [--headless]    starts the mock Guardian, SUMO, the twin (its control-room window), the twin's gateway and the
#                                        Brain's screen on http://127.0.0.1:8080, in that order. Ctrl+C stops them all.
#   scripts/with_twin.sh --prod [--headless]
#                                        the same, but the Guardian is the Guardian team's real one (their Vault and Kafka) and the twin sends
#                                        its readings to it. Setup, once: deploy/brain-vault/README.md ("Run it"). Stops both Vault agents too.
#   scripts/with_twin.sh trigger <kind>  from another terminal: start an incident (rear_end, vehicle_fire, building_fire, red_light_tbone ...)
# One log per process in brain/state/with_twin/. Needs the twin's runtimes in twin/.runtime and `uv sync` done in brain/.
set -euo pipefail
brain="$(cd "$(dirname "$0")/.." && pwd)"
root="$(dirname "$brain")"
twin="$root/twin"
godot="$twin/.runtime/godot/Godot_v4.7.2-stable_linux.x86_64"
tpy="$twin/.runtime/python/bin/python"

if [ "${1:-}" = trigger ]; then
  cd "$root"
  exec "$tpy" - "${2:?usage: scripts/with_twin.sh trigger <kind>}" <<'EOF'
import sys
sys.path.insert(0, "twin/src/tools/mcp")
from mcp_https import McpHttpsClient, client_context
k = "twin/keys/"
operator = McpHttpsClient("https://127.0.0.1:8740/mcp", client_context(k + "twin-operator.cert.pem", k + "twin-operator.key.pem", [k + "triplet-ca.cert.pem"], "1.3"), "operator")
answer = operator.call_tool("trigger_incident", {"kind": sys.argv[1]}, None)
print(answer.get("applied") or answer.get("error") or answer)
EOF
fi

headless=() prod=
for option in "$@"; do
  case "$option" in
    --headless) headless=(--headless) ;;
    --prod) prod=1 ;;
    *) echo "usage: scripts/with_twin.sh [--prod] [--headless] | trigger <kind>" >&2; exit 2 ;;
  esac
done
for file in "$godot" "$tpy" "$brain/.venv/bin/brain"; do
  [ -x "$file" ] || { echo "missing $file (the twin's runtimes go in twin/.runtime; run 'uv sync' in brain/)" >&2; exit 1; }
done
for port in 8766 8740 8741 8080 8820; do
  if ss -ltn | grep -q ":$port "; then echo "port $port is already taken: is the city running somewhere else?" >&2; exit 1; fi
done
[ -f "$twin/keys/city-brain.cert.pem" ] || "$tpy" "$twin/src/tools/mcp/make_keys.py" --dir "$twin/keys" \
  --identity city-twin --identity city-brain --identity guardian --identity twin-operator
logs="$brain/state/with_twin"
mkdir -p "$logs" && rm -f "$logs"/*

pids=() names=()
start() {  # name, directory, command...: each in its own process group, so stopping it also stops what it started (SUMO under the bridge)
  local name=$1 dir=$2
  shift 2
  (cd "$dir" && exec setsid "$@") >"$logs/$name.log" 2>&1 &
  pids+=($!) names+=("$name")
}
stop() {
  trap - EXIT INT TERM
  echo "stopping..."
  if [ -n "$prod" ]; then
    docker rm -f city-twin-vault-prod >/dev/null 2>&1 || true
    (cd "$root/deploy/brain-vault" && docker compose down) >/dev/null 2>&1 || true
    rm -rf "$root/deploy/brain-vault/twin/secrets"
  fi
  for pid in "${pids[@]}"; do kill -TERM -- "-$pid" 2>/dev/null || true; done
  wait 2>/dev/null || true
}
trap stop EXIT
trap 'exit 130' INT TERM
wait_for() {  # what, a shell test, seconds
  local waited=0
  until eval "$2"; do
    sleep 1
    waited=$((waited + 1))
    [ "$waited" -lt "$3" ] || { echo "$1 did not come up in $3 s: see $logs/" >&2; exit 1; }
  done
}

gateway=("$tpy" twin/src/tools/mcp/twin_gateway.py) brain_config=config/partners.city.yaml
if [ -n "$prod" ]; then
  vault="$root/deploy/brain-vault"
  for file in .env auth/role_id auth/secret_id twin/auth/twin-app.role_id twin/auth/twin-app.secret_id; do
    [ -s "$vault/$file" ] || { echo "missing deploy/brain-vault/$file: see deploy/brain-vault/README.md" >&2; exit 1; }
  done
  for tool in docker uv; do command -v "$tool" >/dev/null || { echo "$tool is needed for --prod" >&2; exit 1; }; done
  set -a && . "$vault/.env" && set +a   # VAULT_ADDR and, for HCP Vault, VAULT_NAMESPACE
  echo "1/5 the Guardian team's Vault: the Brain's and the twin's secrets"
  rm -rf "$vault/twin/secrets" && mkdir -p "$vault/twin/secrets" "$vault/twin/run" "$vault/twin/conf"
  (cd "$vault" && docker compose up -d) >>"$logs/vault.log" 2>&1
  docker rm -f city-twin-vault-prod >/dev/null 2>&1 || true
  # The twin's own launcher starts this agent but does not pass the namespace, which HCP Vault needs.
  docker run -d --name city-twin-vault-prod --network host --user "$(id -u):$(id -g)" -e SKIP_SETCAP=1 -e SKIP_CHOWN=1 -e HOME=/tmp -e VAULT_ADDR -e VAULT_NAMESPACE \
    -v "$twin/deploy/vault/agent.hcl:/vault/config/agent.hcl:ro" -v "$vault/twin/auth:/vault/auth:ro" -v "$vault/twin/secrets:/vault/secrets" -v "$vault/twin/run:/vault/run" \
    hashicorp/vault:1.17 agent -config=/vault/config/agent.hcl >>"$logs/vault.log" 2>&1
  wait_for "the Vault agents (docker logs city-twin-vault-prod; an expired secret_id is the usual reason)" \
    "[ -s '$vault/secrets/broker/kafka/brain.password' ] && [ -s '$vault/secrets/signing/guardian/public.pem' ] && [ -s '$vault/twin/secrets/broker/kafka/twin.json' ] && [ -s '$vault/twin/secrets/comm/guardian/twin/public.json' ]" 90
  # The twin's settings, copied (never written through the links) with this run's secrets: it reads the Guardian's public key and its own Vault files from here.
  conf="$vault/twin/conf" && rm -f "$conf/twin.conf"
  for item in "$twin"/* "$twin/.runtime"; do [ "${item##*/}" = twin.conf ] || ln -sfn "$item" "$conf/${item##*/}"; done
  sed -e "/^\[kafka\]/,/^\[vault\]/ s#^guardian_public_key = .*#guardian_public_key = $vault/secrets/signing/guardian/public.pem#" \
      -e "/^\[vault\]/,/^\[encryption\]/ { s#^role_id_file = .*#role_id_file = $vault/twin/auth/twin-app.role_id#; s#^secret_id_file = .*#secret_id_file = $vault/twin/auth/twin-app.secret_id#; s#^secrets_dir = .*#secrets_dir = $vault/twin/secrets#; s#^agent_name = .*#agent_name = city-twin-vault-prod# }" \
      -e "/^\[streams\]/,/^\[kafka_client\]/ s#^enabled = .*#enabled = no#" "$twin/twin.conf" >"$conf/twin.conf"
  # The twin's own certificates (made above) are the ones its gateway trusts, not the Twin team's, which are for their machine.
  brain_config="$vault/twin/brain.yaml"
  sed "s#^  tls: {ca: ../deploy/brain-vault/twin-tls/.*#  tls: {ca: $twin/keys/triplet-ca.cert.pem, cert: $twin/keys/city-brain.cert.pem, key: $twin/keys/city-brain.key.pem}#" "$brain/config/partners.prod.yaml" >"$brain_config"
  # shortcut: CITY_KAFKA_PASSWORD is a dummy: the twin's start-up check wants a password file even with Vault, whose password then replaces it. Drop it once the twin passes its Vault flag there.
  gateway=(env CITY_KAFKA_BOOTSTRAP="$(sed -n 's/^    bootstrap: *//p' "$brain/config/partners.prod.yaml")" CITY_KAFKA_PASSWORD=unused-vault-supplies-it CITY_TWIN_CONF="$conf/twin.conf"
           uv run --no-project --python 3.12 --with confluent-kafka --with cryptography python twin/src/tools/mcp/twin_gateway.py --config "$conf/twin.conf" --layers real)
  (cd "$brain" && uv sync --inexact --extra kafka) >>"$logs/vault.log" 2>&1
  export KAFKA_BRAIN_USERNAME=brain
else
  echo "1/5 mock Guardian";  start guardian "$brain" .venv/bin/python -m mocks.guardian --port 8766
fi
echo "2/5 SUMO traffic";   start sumo "$twin" "$tpy" src/scripts/sumo_bridge.py --ready-file "$logs/sumo.ready"
wait_for "SUMO" "[ -f '$logs/sumo.ready' ]" 120
echo "3/5 the twin city (the first start takes a minute)"
# A pulled twin has script classes its cache does not know yet: they fail to parse and read_all answers with an error.
(cd "$twin" && "$godot" --headless --path src --import) >"$logs/import.log" 2>&1 || { echo "the twin's import failed: see $logs/import.log" >&2; exit 1; }
# The port is named: a headless twin keeps its device API closed unless asked (unified_control_room.gd).
start city "$twin" env CITY_SIM_API_PORT=8820 CITY_SIM_API_READY_FILE="$logs/city.port" "$godot" "${headless[@]}" --path src --scene res://scenes/ControlRoom.tscn
wait_for "the twin city" "[ -s '$logs/city.port' ]" 300
echo "4/5 the twin's gateway"
start gateway "$root" env CITY_SIM_API_PORT="$(cat "$logs/city.port")" "${gateway[@]}"
wait_for "the gateway" "ss -ltn | grep -q ':8740 '" 90
echo "5/5 the Brain"
# --fresh: the twin above is a new city, so what the Brain remembers of the last one (its incidents, its sensors) is gone.
start brain "$brain" .venv/bin/brain serve --live --fresh --config "$brain_config"
wait_for "the Brain" "grep -q 'now decides' '$logs/gateway.log'" 60

echo
echo "Ready. The Brain decides the twin's emergency calls."
echo "  Brain screen:  http://127.0.0.1:8080"
echo "  an incident:   brain/scripts/with_twin.sh trigger rear_end    (another terminal)"
echo "  logs:          $logs/"
echo "Ctrl+C stops everything."
set +e
wait -n "${pids[@]}"
for i in "${!pids[@]}"; do
  kill -0 "${pids[$i]}" 2>/dev/null || echo "${names[$i]} stopped (see $logs/${names[$i]}.log); stopping the rest" >&2
done
exit 1
