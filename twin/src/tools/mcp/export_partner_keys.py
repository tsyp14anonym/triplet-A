"""Bundles of the MCP authentication keys for the partner teams: python export_partner_keys.py [--out twin/keys/export].

The MCP links run inside mutual TLS (twin.conf [twin], INTERFACE.md "Connecting a partner"): every layer proves who it is with a private key
whose certificate the triplet authority (keys/triplet-ca.*) signed, and checks the other side's certificate against that authority. Written:

    export/brain/      for the City Brain team: the authority's certificate, the Brain's certificate and private key, the twin's certificate
    export/guardian/   for the Guardian team: the same for the Guardian
    export/public/     for anyone: the authority's and every layer's certificate (no private key)

Each team gets only its own private key; the authority's private key (triplet-ca.key.pem) and the twin's are never exported. The bundles hold
private keys, so they stay in twin/keys (never committed) and must go to each team over a private channel. Readable by this user only.
"""
from __future__ import annotations

import argparse
import shutil
import stat
from pathlib import Path

TWIN = Path(__file__).resolve().parents[3]
PARTIES = {"brain": "city-brain", "guardian": "guardian"}
NEVER = ("triplet-ca.key.pem", "city-twin.key.pem", "twin-operator.key.pem")

README = """MCP authentication keys for the {team} team ({identity})
=====================================================================

The twin's MCP endpoint (https://<twin host>:8740/mcp) is MCP over TLS 1.3 with a certificate on both sides (mutual TLS).

  triplet-ca.cert.pem      the authority that signed every layer's certificate: trust it, and only it, for the twin
  {identity}.cert.pem   your layer's certificate (common name "{identity}": the twin accepts exactly this name for your layer)
  {identity}.key.pem    your layer's PRIVATE key: keep it secret, never commit it
  city-twin.cert.pem       the twin's certificate (common name "city-twin"): check the twin's name against it

Connect with your certificate and key as the TLS client certificate, verify the server against triplet-ca.cert.pem and expect the name
city-twin. What your layer may call is twin.conf [partner:{role}] allow on the twin's side.
Certificates valid until: {until}.
"""


def _copy(source: Path, target: Path, private: bool) -> None:
    shutil.copyfile(source, target)
    target.chmod(stat.S_IRUSR | stat.S_IWUSR if private else stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)


def export(keys: Path, out: Path) -> list[Path]:
    from cryptography import x509
    out.mkdir(parents=True, exist_ok=True)
    out.chmod(0o700)
    written = []
    public = out / "public"
    public.mkdir(exist_ok=True)
    for certificate in sorted(keys.glob("*.cert.pem")):
        _copy(certificate, public / certificate.name, private=False)
        written.append(public / certificate.name)
    for role, identity in PARTIES.items():
        folder = out / role
        folder.mkdir(exist_ok=True)
        folder.chmod(0o700)
        for name, private in (("triplet-ca.cert.pem", False), (f"{identity}.cert.pem", False), (f"{identity}.key.pem", True), ("city-twin.cert.pem", False)):
            assert name not in NEVER
            _copy(keys / name, folder / name, private)
            written.append(folder / name)
        until = x509.load_pem_x509_certificate((keys / f"{identity}.cert.pem").read_bytes()).not_valid_after_utc.date().isoformat()
        (folder / "README.txt").write_text(README.format(team="City Brain" if role == "brain" else "Guardian", identity=identity, role=role, until=until))
        written.append(folder / "README.txt")
    return written


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--keys", default=str(TWIN / "keys"))
    parser.add_argument("--out", default=str(TWIN / "keys" / "export"))
    arguments = parser.parse_args()
    for path in export(Path(arguments.keys), Path(arguments.out)):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
