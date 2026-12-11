"""The twin's Vault secrets, as its Vault Agent renders them: the broker user and authority, the JWE keys, rotation and the rotator's trigger.

No Vault is needed: the files are written here exactly as the agent's templates write them ({{ .Data | toJSON }} of a KV v2 read), with the
field names the Guardian team's rotator uses (public_key, kid, fingerprint / private_key, kid, active_after).
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

import helpers  # noqa: F401  (paths)

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa, x25519

import twin_jwe
import twin_vault

CA = "-----BEGIN CERTIFICATE-----\nMIIBfake\n-----END CERTIFICATE-----"


def pem_pair(kind: str = "x25519") -> tuple[object, str, str]:
    private = x25519.X25519PrivateKey.generate() if kind == "x25519" else rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    public_pem = private.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    return private, private_pem, public_pem


class Rendered:
    """A secrets folder written like the agent writes it."""

    def __init__(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="cgz-vault-"))

    def write(self, path: str, data: dict) -> None:
        file = self.root / f"{path}.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(json.dumps({"data": data, "metadata": {"version": 1}}))
        stamp = time.time_ns() + int(1e6)
        os.utime(file, ns=(stamp, stamp))      # a rewrite within the same tick still looks changed

    def public(self, owner: str, public_pem: str, kid: str) -> None:
        self.write(f"comm/{owner}/twin/public", {"public_key": public_pem, "kid": kid, "created_at": 0, "fingerprint": hashlib.sha256(public_pem.encode()).hexdigest()})

    def private(self, peer: str, private_pem: str, kid: str) -> None:
        self.write(f"comm/twin/{peer}/private", {"private_key": private_pem, "kid": kid, "active_after": 0})


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def make(rendered: Rendered, clock: Clock | None = None, **conf) -> twin_vault.VaultSecrets:
    return twin_vault.VaultSecrets(twin_vault.VaultConf(secrets_dir=rendered.root, adopt_after_s=60, grace_s=3600, **conf), clock=clock or Clock())


class VaultSecretsTest(unittest.TestCase):
    def test_broker_user_and_authority_become_sasl_ssl(self):
        rendered = Rendered()
        rendered.write("broker/kafka/twin", {"username": "twin", "password": "s3cret"})
        rendered.write("broker/kafka/ca", {"ca_cert": CA})
        secrets = make(rendered)
        secrets.refresh()
        security = twin_vault.KafkaSecurity(secrets.conf, twin_vault.EncryptionConf(), "real", secrets=secrets)
        security.vault_active = True
        conf = security.properties({"bootstrap.servers": "broker:9093", "security.protocol": "SASL_PLAINTEXT", "sasl.mechanism": "PLAIN"})
        self.assertEqual(conf["security.protocol"], "SASL_SSL")
        self.assertEqual((conf["sasl.username"], conf["sasl.password"], conf["sasl.mechanism"]), ("twin", "s3cret", "PLAIN"))
        self.assertIn("BEGIN CERTIFICATE", conf["ssl.ca.pem"])
        self.assertEqual(conf["bootstrap.servers"], "broker:9093")

    def test_other_field_names_and_missing_secrets(self):
        rendered = Rendered()
        secrets = make(rendered)
        security = twin_vault.KafkaSecurity(secrets.conf, twin_vault.EncryptionConf(), "real", secrets=secrets)
        security.vault_active = True
        with self.assertRaises(twin_vault.NotReady):
            security.properties({"bootstrap.servers": "b:1"})
        rendered.write("broker/kafka/twin", {"sasl_username": "twin", "sasl_password": "pw-Zq81", "sasl_mechanism": "scram-sha-512", "bootstrap_servers": "vault-broker:9094"})
        rendered.write("broker/kafka/ca", {"pem_bundle": CA})
        secrets.refresh()
        conf = security.properties({"bootstrap.servers": "b:1"})
        self.assertEqual((conf["sasl.mechanism"], conf["bootstrap.servers"]), ("SCRAM-SHA-512", "vault-broker:9094"))
        self.assertIn("BEGIN CERTIFICATE", conf["ssl.ca.pem"])
        self.assertNotIn("pw-Zq81", json.dumps(secrets.status()))       # values are never in the status

    def test_seal_for_the_guardian_and_never_in_clear(self):
        rendered = Rendered()
        guardian_private, _, guardian_public = pem_pair()
        secrets = make(rendered)
        encryption = twin_vault.EncryptionConf(enabled="yes")
        security = twin_vault.KafkaSecurity(secrets.conf, encryption, "real", secrets=secrets)
        with self.assertRaises(twin_vault.NotReady):
            security.seal("guardian", '{"device_id":"AIR-F.1"}')       # no key yet: refused, not sent in clear
        rendered.public("guardian", guardian_public, "guardian-twin-1")
        secrets.refresh()
        token = security.seal(security.recipient("telemetry"), '{"device_id":"AIR-F.1"}')
        self.assertEqual(twin_jwe.header_of(token)["kid"], "guardian-twin-1")
        self.assertEqual(twin_jwe.decrypt(token, [("guardian-twin-1", guardian_private)]), b'{"device_id":"AIR-F.1"}')

    def test_tampered_public_key_is_refused(self):
        rendered = Rendered()
        _, _, public_pem = pem_pair()
        rendered.write("comm/guardian/twin/public", {"public_key": public_pem, "kid": "k", "fingerprint": "0" * 64})
        secrets = make(rendered)
        secrets.refresh()
        self.assertIsNone(secrets.encryption_key("guardian"))
        self.assertIn("fingerprint", secrets.status()["problems"]["comm/guardian/twin/public"])

    def test_rotation_adopts_a_new_public_key_after_the_wait(self):
        rendered, clock = Rendered(), Clock()
        _, _, first = pem_pair("rsa")
        _, _, second = pem_pair("rsa")
        rendered.public("brain", first, "brain-twin-1")
        secrets = make(rendered, clock)
        secrets.refresh()
        self.assertEqual(secrets.encryption_key("brain")[0], "brain-twin-1")
        rendered.public("brain", second, "brain-twin-2")
        clock.now += 5
        self.assertTrue(secrets.refresh())
        self.assertEqual(secrets.encryption_key("brain")[0], "brain-twin-1")    # the Brain's agent may not have the new private key yet
        clock.now += 61
        self.assertEqual(secrets.encryption_key("brain")[0], "brain-twin-2")

    def test_rotation_keeps_the_old_private_key_for_the_grace_time(self):
        rendered, clock = Rendered(), Clock()
        old_private, old_pem, _ = pem_pair()
        new_private, new_pem, _ = pem_pair()
        rendered.private("guardian", old_pem, "twin-guardian-1")
        secrets = make(rendered, clock)
        secrets.refresh()
        in_flight = twin_jwe.encrypt("verdict", old_private.public_key(), kid="twin-guardian-1")
        rendered.private("guardian", new_pem, "twin-guardian-2")
        clock.now += 1
        secrets.refresh()
        security = twin_vault.KafkaSecurity(secrets.conf, twin_vault.EncryptionConf(enabled="yes"), "real", secrets=secrets)
        self.assertEqual(security.open("guardian", in_flight), b"verdict")
        self.assertEqual(security.open("guardian", twin_jwe.encrypt("next", new_private.public_key(), kid="twin-guardian-2")), b"next")
        self.assertEqual(security.open("guardian", b'{"clear":true}'), b'{"clear":true}')
        clock.now += 3601
        with self.assertRaises(twin_jwe.JweError):
            security.open("guardian", in_flight)

    def test_subscribers_hear_of_a_change_and_the_password_is_swapped_in_place(self):
        rendered = Rendered()
        rendered.write("broker/kafka/twin", {"username": "twin", "password": "one"})
        rendered.write("broker/kafka/ca", {"ca": CA})
        secrets = make(rendered)
        secrets.refresh()
        heard = []
        secrets.subscribe(lambda s: heard.append(s.generation))
        security = twin_vault.KafkaSecurity(secrets.conf, twin_vault.EncryptionConf(), "real", secrets=secrets)
        security.vault_active = True
        before = security.connection()
        rendered.write("broker/kafka/twin", {"username": "twin", "password": "two"})
        self.assertTrue(secrets.refresh())
        self.assertEqual(len(heard), 1)
        self.assertEqual(security.connection(), before)                  # same broker and authority: no reconnect

        class Client:
            given = None

            def set_sasl_credentials(self, user, password):
                Client.given = (user, password)

        self.assertTrue(security.refresh_credentials(Client()))
        self.assertEqual(Client.given, ("twin", "two"))

    def test_rotation_trigger_endpoint(self):
        rendered = Rendered()
        secrets = make(rendered, trigger_port=0)
        restarted = []

        def restart():
            restarted.append(1)
            rendered.write("broker/kafka/twin", {"username": "twin", "password": "fresh"})
            return "agent restarted"

        trigger = twin_vault.RotationTrigger(secrets.conf, secrets, restart=restart)
        trigger.conf.trigger_port = 0
        trigger.start(["127.0.0.1"])
        port = trigger.servers[0].server_address[1]
        try:
            request = urllib.request.Request(f"http://127.0.0.1:{port}/rotation", data=json.dumps({"rotation": True}).encode(), method="POST",
                                             headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=20) as response:
                body = json.loads(response.read())
            self.assertEqual(response.status, 202)
            self.assertTrue(body["changed"])
            self.assertEqual(restarted, [1])
            self.assertNotIn("fresh", json.dumps(body))
        finally:
            trigger.stop()

    def test_off_without_vault(self):
        vault, encryption = twin_vault.VaultConf(address=""), twin_vault.EncryptionConf()
        security = twin_vault.KafkaSecurity(vault, encryption, "real")
        self.assertFalse(security.vault_active or security.encrypting)
        self.assertIsNone(security.secrets)
        base = {"bootstrap.servers": "b:1", "security.protocol": "SASL_PLAINTEXT"}
        self.assertEqual(security.properties(base), base)
        self.assertEqual(security.seal(security.recipient("telemetry"), "clear"), "clear")
        self.assertFalse(twin_vault.KafkaSecurity(vault, encryption, "mock").vault_active)


if __name__ == "__main__":
    unittest.main()
