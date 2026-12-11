"""What the Brain's container runs: `run.py brain`.

It is the production configuration (brain/config/partners.prod.yaml: the real Twin, the Guardian's own Kafka and Vault) with one change,
the one brain/scripts/with_twin.sh --prod makes too: the Twin's mutual-TLS files are the ones this machine's Twin generated, because the
Twin team's certificates are valid for their own machine only. The paths in that file are relative to /app, so the Vault agent's folder is
mounted at /deploy/brain-vault (docker-compose.yml).
"""

import os
import re
import sys
from pathlib import Path

import yaml

APP = Path("/app")
KEYS = Path("/city/twin/keys")
SETTINGS = Path("/tmp/brain.partners.yaml")
PORT = "8790"


def production() -> dict:
    text = (APP / "config" / "partners.prod.yaml").read_text(encoding="utf-8")
    tls = f"  tls: {{ca: {KEYS}/triplet-ca.cert.pem, cert: {KEYS}/city-brain.cert.pem, key: {KEYS}/city-brain.key.pem}}"
    text, changed = re.subn(r"^  tls: \{ca: \.\./deploy/brain-vault/twin-tls/.*$", tls, text, flags=re.MULTILINE)
    if not changed:
        sys.exit("config/partners.prod.yaml no longer names the Twin team's certificates where run.py looks for them")
    return yaml.safe_load(text)


def mock_guardian(partners: dict) -> dict:
    """deploy/city/mock-guardian.yml: the Brain asks its own stand-in instead of reading the real Guardian's verdicts."""
    return {**partners, "guardian": {"adapter": "rest", "url": "http://127.0.0.1:8766", "verdict_deadline_ms": 2000}}


if __name__ == "__main__":
    if (sys.argv[1] if len(sys.argv) > 1 else "") != "brain":
        sys.exit("usage: run.py brain")
    partners = production()
    if os.environ.get("CITY_GUARDIAN") == "mock":
        partners = mock_guardian(partners)
    SETTINGS.write_text(yaml.safe_dump(partners, sort_keys=False), encoding="utf-8")
    os.execvp("brain", ["brain", "serve", "--live", "--host", "127.0.0.1", "--port", PORT, "--config", str(SETTINGS)])
