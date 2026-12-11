#!/usr/bin/env bash
# The agent against a throwaway Vault that holds fake secrets under the Guardian's real brain-app policy:
# it writes them all, and picks up a rotation. Needs Docker, openssl and uv. Takes about a minute.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
tmp=$(mktemp -d)
mkdir "$tmp/auth" "$tmp/secrets"
server=brain-vault-test-server
port=18200

export VAULT_ADDR=http://127.0.0.1:$port BRAIN_VAULT_AUTH=$tmp/auth BRAIN_VAULT_SECRETS=$tmp/secrets
BRAIN_UID=$(id -u) BRAIN_GID=$(id -g)
export BRAIN_UID BRAIN_GID
unset VAULT_NAMESPACE
agent() { docker compose -p brain-vault-test -f "$here/compose.yaml" "$@"; }
v() { docker exec -i -e VAULT_ADDR=http://127.0.0.1:8200 -e VAULT_TOKEN=root "$server" vault "$@"; }

cleanup() {
  agent down >/dev/null 2>&1 || true
  docker rm -f "$server" >/dev/null 2>&1 || true
  rm -rf "$tmp"
}
trap cleanup EXIT

docker run -d --name "$server" -p 127.0.0.1:$port:8200 -e VAULT_DEV_ROOT_TOKEN_ID=root \
  -v "$repo/guardian/infra/vault/policies/brain-app.hcl:/brain-app.hcl:ro" hashicorp/vault:1.17 >/dev/null
for _ in $(seq 30); do v status >/dev/null 2>&1 && break; sleep 1; done

v auth enable approle >/dev/null
v policy write brain-app /brain-app.hcl >/dev/null
v write auth/approle/role/brain-app token_policies=brain-app token_ttl=15m >/dev/null
v read -field=role_id auth/approle/role/brain-app/role-id >"$tmp/auth/role_id"
v write -f -field=secret_id auth/approle/role/brain-app/secret-id >"$tmp/auth/secret_id"

put_key() { printf '%s' "$2" | v kv put "secret/$1" private_key=- >/dev/null; }
first=$(openssl genpkey -algorithm X25519)
second=$(openssl genpkey -algorithm X25519)
put_key comm/brain/guardian/private "$first"
put_key comm/brain/twin/private "$first"
v kv put secret/comm/guardian/brain/public public_key=guardian-public >/dev/null
v kv put secret/comm/twin/brain/public public_key=twin-public >/dev/null
v kv put secret/broker/kafka/brain username=brain password=password-1 >/dev/null
v kv put secret/broker/kafka/ca ca_crt=fake-ca >/dev/null
v kv put secret/signing/guardian/public public_key=verdict-public >/dev/null

expect() { # file, content
  for _ in $(seq 90); do
    if [[ -f "$tmp/secrets/$1" && "$(cat "$tmp/secrets/$1")" == "$2" ]]; then echo "ok  $1"; return; fi
    sleep 1
  done
  echo "FAIL  $1"
  agent logs --tail 30
  exit 1
}

agent up -d >/dev/null 2>&1
echo "-- first render"
expect comm/brain/guardian/private.pem "$first"
expect comm/brain/guardian/private.prev.pem ""
expect comm/brain/twin/private.pem "$first"
expect comm/guardian/brain/public.pem guardian-public
expect comm/twin/brain/public.pem twin-public
expect broker/kafka/brain.password password-1
expect broker/kafka/ca.crt fake-ca
expect signing/guardian/public.pem verdict-public

echo "-- after a rotation"
put_key comm/brain/guardian/private "$second"
v kv put secret/broker/kafka/brain username=brain password=password-2 >/dev/null
expect comm/brain/guardian/private.pem "$second"
expect comm/brain/guardian/private.prev.pem "$first"
expect broker/kafka/brain.password password-2

(cd "$repo/brain" && uv run python -c "
from brain.adapters.guardian_kafka import load_jwe_private_keys
assert len(load_jwe_private_keys('$tmp/secrets/comm/brain/guardian/private.pem')) == 2")
echo "ok  the Brain loads the current and previous key"
