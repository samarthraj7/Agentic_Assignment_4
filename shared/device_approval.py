"""P-256 approval signatures created by a paired phone with WebCrypto."""
from __future__ import annotations

import base64
import hashlib

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.hashes import SHA256

from shared.signing import canonical


def _decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def device_id_for(public_jwk: dict) -> str:
    return hashlib.sha256(canonical(public_jwk)).hexdigest()[:24]


def verify_device_signature(public_jwk: dict, payload: dict, signature: str) -> bool:
    try:
        if public_jwk.get("kty") != "EC" or public_jwk.get("crv") != "P-256":
            return False
        key = ec.EllipticCurvePublicNumbers(
            int.from_bytes(_decode(public_jwk["x"]), "big"),
            int.from_bytes(_decode(public_jwk["y"]), "big"), ec.SECP256R1()).public_key()
        raw = _decode(signature)
        if len(raw) != 64:
            return False
        der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
        key.verify(der, canonical(payload), ec.ECDSA(SHA256()))
        return True
    except (InvalidSignature, KeyError, TypeError, ValueError):
        return False


def validate_decision_payload(payload: dict, approval_id: str, device_id: str) -> bool:
    return (payload.get("approval_id") == approval_id and payload.get("device_id") == device_id
            and payload.get("decision") in ("approved", "denied")
            and isinstance(payload.get("nonce"), str) and len(payload["nonce"]) >= 16
            and isinstance(payload.get("issued_at"), (int, float))
            and isinstance(payload.get("limits", {}), dict) and isinstance(payload.get("reason", ""), str))
