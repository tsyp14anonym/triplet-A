"""JWE (RFC 7516) for what the twin sends to the other layers, in the form the Guardian and the Brain read it.

Compact serialization, content encrypted with A256GCM. The content key is agreed with the recipient's public key from Vault:
  * X25519 (or an EC curve): ECDH-ES+A256KW (the Guardian's default), or ECDH-ES (direct) when asked;
  * RSA: RSA-OAEP-256.
The header carries the key id (`kid`) Vault gives the key, so a recipient that holds more than one key (during a rotation) picks the right one.
This is the same construction as guardian_layer/consumer_producer/kafka_consumer/jobs/jwe.py (encrypt_jwe / decrypt_from_peer) and the Brain's
adapters/guardian_kafka.py (decrypt_jwe); tests/layers/test_vault_jwe.py checks both against this module.

Only the `cryptography` package is used.
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import struct
from typing import Any, Iterable

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa, x25519
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.concatkdf import ConcatKDFHash
from cryptography.hazmat.primitives.keywrap import InvalidUnwrap, aes_key_unwrap, aes_key_wrap

ENC = "A256GCM"
CURVES = {"P-256": ec.SECP256R1, "P-384": ec.SECP384R1, "P-521": ec.SECP521R1}
CURVE_NAMES = {"secp256r1": "P-256", "secp384r1": "P-384", "secp521r1": "P-521"}
KEY_WRAP_BITS = {"ECDH-ES+A128KW": 128, "ECDH-ES+A192KW": 192, "ECDH-ES+A256KW": 256}
ENC_BITS = {"A128GCM": 128, "A192GCM": 192, "A256GCM": 256}


class JweError(ValueError):
    """The payload is not a JWE this module can open, or it does not decrypt with any key given."""


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unb64u(text: str) -> bytes:
    try:
        return base64.b64decode(str(text) + "=" * (-len(str(text)) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError) as error:
        raise JweError(f"bad base64url: {error}") from error


# ------------------------------------------------------------------------------------------------- keys

def load_public_key(text: str) -> Any:
    """A public key as Vault holds it: PEM, base64 DER, or a JWK (JSON)."""
    text = str(text).strip()
    if text.startswith("{"):
        return jwk_public_key(json.loads(text))
    if text.startswith("-----BEGIN"):
        key = serialization.load_pem_public_key(text.encode())
    else:
        key = serialization.load_der_public_key(base64.b64decode(text, validate=True))
    if not isinstance(key, (x25519.X25519PublicKey, ec.EllipticCurvePublicKey, rsa.RSAPublicKey)):
        raise JweError(f"a {type(key).__name__} cannot receive a JWE")
    return key


def load_private_key(text: str) -> Any:
    """A private key as Vault holds it: PEM (PKCS#8) or base64 DER."""
    text = str(text).strip()
    if text.startswith("-----BEGIN"):
        key = serialization.load_pem_private_key(text.encode(), password=None)
    else:
        key = serialization.load_der_private_key(base64.b64decode(text, validate=True), password=None)
    if not isinstance(key, (x25519.X25519PrivateKey, ec.EllipticCurvePrivateKey, rsa.RSAPrivateKey)):
        raise JweError(f"a {type(key).__name__} cannot open a JWE")
    return key


def jwk_public_key(jwk: dict) -> Any:
    if jwk.get("kty") == "OKP" and jwk.get("crv") == "X25519":
        return x25519.X25519PublicKey.from_public_bytes(unb64u(jwk["x"]))
    if jwk.get("kty") == "EC" and jwk.get("crv") in CURVES:
        return ec.EllipticCurvePublicNumbers(int.from_bytes(unb64u(jwk["x"]), "big"), int.from_bytes(unb64u(jwk["y"]), "big"),
                                             CURVES[jwk["crv"]]()).public_key()
    if jwk.get("kty") == "RSA":
        return rsa.RSAPublicNumbers(int.from_bytes(unb64u(jwk["e"]), "big"), int.from_bytes(unb64u(jwk["n"]), "big")).public_key()
    raise JweError(f"unsupported key in the header: {jwk.get('kty')} {jwk.get('crv', '')}")


def _epk(key: Any) -> dict:
    if isinstance(key, x25519.X25519PublicKey):
        return {"kty": "OKP", "crv": "X25519", "x": b64u(key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))}
    numbers = key.public_numbers()
    size = (key.curve.key_size + 7) // 8
    return {"kty": "EC", "crv": CURVE_NAMES[key.curve.name], "x": b64u(numbers.x.to_bytes(size, "big")), "y": b64u(numbers.y.to_bytes(size, "big"))}


def _agree(private: Any, public: Any) -> bytes:
    if isinstance(private, x25519.X25519PrivateKey) and isinstance(public, x25519.X25519PublicKey):
        return private.exchange(public)
    if isinstance(private, ec.EllipticCurvePrivateKey) and isinstance(public, ec.EllipticCurvePublicKey):
        return private.exchange(ec.ECDH(), public)
    raise JweError("the key types do not match for ECDH")


def _concat_kdf(secret: bytes, algorithm_id: str, bits: int, header: dict) -> bytes:
    """RFC 7518 4.6.2: Concat KDF over SHA-256 with AlgorithmID, PartyUInfo (apu), PartyVInfo (apv) and the key length in bits."""
    def prefixed(data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + data
    apu = unb64u(header["apu"]) if "apu" in header else b""
    apv = unb64u(header["apv"]) if "apv" in header else b""
    other = prefixed(algorithm_id.encode("ascii")) + prefixed(apu) + prefixed(apv) + struct.pack(">I", bits)
    return ConcatKDFHash(algorithm=hashes.SHA256(), length=bits // 8, otherinfo=other).derive(secret)


def _oaep() -> padding.OAEP:
    return padding.OAEP(mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None)


# ------------------------------------------------------------------------------------------------- encrypt / decrypt

def default_alg(public_key: Any) -> str:
    return "RSA-OAEP-256" if isinstance(public_key, rsa.RSAPublicKey) else "ECDH-ES+A256KW"


def encrypt(plaintext: bytes | str, public_key: Any, kid: str = "", alg: str = "", enc: str = ENC) -> str:
    """The compact JWE of `plaintext` for the holder of `public_key`."""
    data = plaintext.encode("utf-8") if isinstance(plaintext, str) else bytes(plaintext)
    if enc not in ENC_BITS:
        raise JweError(f"unsupported content encryption {enc}")
    alg = alg or default_alg(public_key)
    header: dict[str, Any] = {"alg": alg, "enc": enc}
    if kid:
        header["kid"] = kid
    if isinstance(public_key, rsa.RSAPublicKey):
        if alg != "RSA-OAEP-256":
            raise JweError(f"{alg} does not go with an RSA key")
        cek = os.urandom(ENC_BITS[enc] // 8)
        encrypted_key = public_key.encrypt(cek, _oaep())
    elif isinstance(public_key, (x25519.X25519PublicKey, ec.EllipticCurvePublicKey)):
        ephemeral = x25519.X25519PrivateKey.generate() if isinstance(public_key, x25519.X25519PublicKey) else ec.generate_private_key(public_key.curve)
        header["epk"] = _epk(ephemeral.public_key())
        secret = _agree(ephemeral, public_key)
        if alg == "ECDH-ES":
            cek, encrypted_key = _concat_kdf(secret, enc, ENC_BITS[enc], header), b""
        elif alg in KEY_WRAP_BITS:
            cek = os.urandom(ENC_BITS[enc] // 8)
            encrypted_key = aes_key_wrap(_concat_kdf(secret, alg, KEY_WRAP_BITS[alg], header), cek)
        else:
            raise JweError(f"{alg} does not go with an {type(public_key).__name__}")
    else:
        raise JweError(f"a {type(public_key).__name__} cannot receive a JWE")
    protected = b64u(json.dumps(header, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    iv = os.urandom(12)
    sealed = AESGCM(cek).encrypt(iv, data, protected.encode("ascii"))
    return ".".join((protected, b64u(encrypted_key), b64u(iv), b64u(sealed[:-16]), b64u(sealed[-16:])))


def looks_like_jwe(raw: bytes | str) -> bool:
    text = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
    text = text.strip()
    return text.count(".") == 4 and text.startswith("eyJ")


def header_of(token: str) -> dict:
    try:
        header = json.loads(unb64u(token.strip().split(".")[0]))
    except (ValueError, IndexError) as error:
        raise JweError(f"bad JWE header: {error}") from error
    if not isinstance(header, dict) or "alg" not in header or "enc" not in header:
        raise JweError("the JWE header has no alg or enc")
    return header


def decrypt(token: bytes | str, keys: Iterable[tuple[str, Any]]) -> bytes:
    """Opens a compact JWE with the first of `keys` ([(kid, private key)], the one named by the header's kid tried first) that fits."""
    text = (token.decode("utf-8") if isinstance(token, (bytes, bytearray)) else str(token)).strip()
    parts = text.split(".")
    if len(parts) != 5:
        raise JweError("a compact JWE has five parts")
    header = header_of(text)
    alg, enc, kid = str(header["alg"]), str(header["enc"]), str(header.get("kid", ""))
    if enc not in ENC_BITS:
        raise JweError(f"unsupported content encryption {enc}")
    encrypted_key, iv, ciphertext, tag = (unb64u(part) for part in parts[1:])
    ordered = sorted(list(keys), key=lambda entry: 0 if kid and entry[0] == kid else 1)
    if not ordered:
        raise JweError("no private key to open the JWE with")
    last = "no key fits"
    for _, key in ordered:
        try:
            if alg == "RSA-OAEP-256" and isinstance(key, rsa.RSAPrivateKey):
                cek = key.decrypt(encrypted_key, _oaep())
            elif alg == "ECDH-ES" or alg in KEY_WRAP_BITS:
                secret = _agree(key, jwk_public_key(header.get("epk") or {}))
                if alg == "ECDH-ES":
                    cek = _concat_kdf(secret, enc, ENC_BITS[enc], header)
                else:
                    cek = aes_key_unwrap(_concat_kdf(secret, alg, KEY_WRAP_BITS[alg], header), encrypted_key)
            else:
                last = f"{alg} does not go with a {type(key).__name__}"
                continue
            return AESGCM(cek).decrypt(iv, ciphertext + tag, parts[0].encode("ascii"))
        except (InvalidTag, InvalidUnwrap, ValueError, JweError) as error:
            last = str(error) or type(error).__name__
    raise JweError(f"the JWE does not open with the keys held ({last})")
