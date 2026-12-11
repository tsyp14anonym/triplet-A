"""The twin's JWE opens with the partners' own decoders (and theirs with the twin's), for every key type Vault may hold.

The oracles are the partners' code in the triplet checkout (.runtime/remote): the Guardian's jobs/jwe.py (what its Flink job runs to decrypt
telemetry-ingest) and the Brain's adapters/guardian_kafka.py decrypt_jwe. Without that checkout the cross checks are skipped.
"""
from __future__ import annotations

import importlib.util
import logging
import sys
import types
import unittest

import helpers

from cryptography.hazmat.primitives.asymmetric import ec, rsa, x25519

import twin_jwe  # noqa: E402

GUARDIAN_JWE = helpers.TWIN / ".runtime/remote/guardian/src/guardian_layer/consumer_producer/kafka_consumer/jobs/jwe.py"
BRAIN_KAFKA = helpers.TWIN / ".runtime/remote/brain/src/brain/adapters/guardian_kafka.py"
KEYS = {"x25519": lambda: x25519.X25519PrivateKey.generate(), "p256": lambda: ec.generate_private_key(ec.SECP256R1()),
        "rsa": lambda: rsa.generate_private_key(public_exponent=65537, key_size=2048)}


def guardian_oracle():
    if not GUARDIAN_JWE.is_file():
        raise unittest.SkipTest("no Guardian checkout in .runtime/remote")
    for name in ("guardian_layer", "guardian_layer.utils"):
        sys.modules.setdefault(name, types.ModuleType(name))
    logger = types.ModuleType("guardian_layer.utils.logger")
    logger.get_logger = logging.getLogger
    sys.modules.setdefault("guardian_layer.utils.logger", logger)
    spec = importlib.util.spec_from_file_location("guardian_jwe_oracle", GUARDIAN_JWE)
    module = importlib.util.module_from_spec(spec)
    sys.modules["guardian_jwe_oracle"] = module
    spec.loader.exec_module(module)
    return module


def brain_oracle():
    """The Brain's decrypt_jwe (and the helper it uses), cut out of its module so the Brain's package does not need to be importable."""
    if not BRAIN_KAFKA.is_file():
        raise unittest.SkipTest("no Brain checkout in .runtime/remote")
    source = BRAIN_KAFKA.read_text()
    start = source.index("def _b64u(")
    end = source.index("\ndef load_jwe_private_key", start)
    namespace: dict = {}
    exec("import base64, binascii, json\nfrom typing import Any\nfrom cryptography.exceptions import InvalidTag\n"
         "from cryptography.hazmat.primitives import hashes\nfrom cryptography.hazmat.primitives.asymmetric import ec, padding, x25519\n"
         "from cryptography.hazmat.primitives.ciphers.aead import AESGCM\nfrom cryptography.hazmat.primitives.kdf.concatkdf import ConcatKDFHash\n"
         "from cryptography.hazmat.primitives.keywrap import aes_key_unwrap\n" + source[start:end], namespace)
    return namespace["decrypt_jwe"]


class JweTest(unittest.TestCase):
    def test_round_trip_every_key_type(self):
        for kind, make in KEYS.items():
            with self.subTest(kind=kind):
                private = make()
                token = twin_jwe.encrypt('{"device_id":"AIR-F.1"}', private.public_key(), kid="twin-guardian-1")
                self.assertTrue(twin_jwe.looks_like_jwe(token))
                self.assertEqual(twin_jwe.header_of(token)["kid"], "twin-guardian-1")
                self.assertEqual(twin_jwe.decrypt(token, [("twin-guardian-1", private)]), b'{"device_id":"AIR-F.1"}')

    def test_wrong_key_and_tampering_are_refused(self):
        private = x25519.X25519PrivateKey.generate()
        token = twin_jwe.encrypt("secret", private.public_key())
        with self.assertRaises(twin_jwe.JweError):
            twin_jwe.decrypt(token, [("", x25519.X25519PrivateKey.generate())])
        parts = token.split(".")
        parts[3] = ("A" if parts[3][0] != "A" else "B") + parts[3][1:]
        with self.assertRaises(twin_jwe.JweError):
            twin_jwe.decrypt(".".join(parts), [("", private)])

    def test_guardian_opens_the_twins_jwe(self):
        guardian = guardian_oracle()
        for kind, alg in (("x25519", ""), ("x25519", "ECDH-ES"), ("p256", ""), ("rsa", "")):
            with self.subTest(kind=kind, alg=alg):
                private = KEYS[kind]()
                token = twin_jwe.encrypt('{"hello":"guardian"}', private.public_key(), kid="k1", alg=alg)
                parsed, _ = guardian.parse_jwe_parts(token)
                self.assertEqual(guardian.decrypt_jwe_with_candidates(parsed, [("k1", private)]), b'{"hello":"guardian"}')

    def test_twin_opens_the_guardians_jwe(self):
        guardian = guardian_oracle()
        for kind, make in KEYS.items():
            with self.subTest(kind=kind):
                private = make()
                self.assertEqual(twin_jwe.decrypt(guardian.encrypt_jwe(b"verdict", private.public_key(), kid="k2"), [("k2", private)]), b"verdict")

    def test_brain_opens_the_twins_jwe(self):
        decrypt = brain_oracle()
        for kind in ("x25519", "p256", "rsa"):
            with self.subTest(kind=kind):
                private = KEYS[kind]()
                self.assertEqual(decrypt(twin_jwe.encrypt('{"stream":"read_city"}', private.public_key(), kid="k3"), private), b'{"stream":"read_city"}')


if __name__ == "__main__":
    unittest.main()
