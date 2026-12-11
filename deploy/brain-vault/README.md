# The Brain's Vault Agent

Logs in to the Guardian's Vault as `brain-app` and keeps the Brain's secrets in `secrets/` on this machine. When the Guardian's rotator
replaces one, the file changes within 30 s and the Brain uses it without a restart. No endpoint for the rotator to call is needed.

## Run it

Four things hold what the other teams gave you. All are ignored by Git: **never commit them.**

| File | What goes in it | From |
| --- | --- | --- |
| `.env` | `VAULT_ADDR=https://<their-vault>:8200` (and `VAULT_NAMESPACE=admin` for HCP Vault) | Guardian team |
| `auth/role_id`, `auth/secret_id` | the `brain-app` AppRole | Guardian team |
| `twin/auth/twin-app.role_id`, `twin/auth/twin-app.secret_id` | the `twin-app` AppRole, to run the Twin on this machine | Guardian team |
| `twin-tls/` | `triplet-ca.cert.pem`, `city-brain.cert.pem`, `city-brain.key.pem` | Twin team |

Then the whole system (both Vault agents, SUMO, the Twin, the Brain) starts with one command, and Ctrl+C stops it all:

```bash
brain/scripts/with_twin.sh --prod [--headless]      # from the repository root; then, in another terminal:
brain/scripts/with_twin.sh trigger rear_end
```

The Twin sends its readings to the Guardian's `telemetry-ingest`; the Brain reads the verdicts. With the Guardian's processing off, the
readings still go out but no verdict comes back, so the Brain holds every action. In containers instead of on the host, from the repository root: `docker compose up -d --build --wait` starts both Vault agents, the Twin and the Brain, and `docker compose run --rm trigger rear_end` starts an incident. By hand, only the Brain, from this folder:

```bash
docker compose up -d                 # the agent logs in and writes the secrets into secrets/
find secrets -type f                 # within a minute: the Kafka password and CA, the verdict key, the JWE key
cd ../../brain
KAFKA_BRAIN_USERNAME=brain uv run --extra kafka brain serve --live --config config/partners.prod.yaml
```

The broker's addresses are in `brain/config/partners.prod.yaml`. If your user id is not 1000, add `BRAIN_UID=$(id -u) BRAIN_GID=$(id -g)`
before `docker compose`.

**The `secret_id` lasts 30 days** (`secret_id_ttl=720h` in the Guardian's Vault setup). When it runs out, write a new one to
`auth/secret_id` and run `docker compose restart`.

**The Twin's certificates are valid for `localhost` only**: run the Twin and the Brain on the same machine.

## Check it

`./test.sh` runs the agent against a throwaway local Vault with fake secrets and one rotation.
