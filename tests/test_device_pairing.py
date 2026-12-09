import base64
import time

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.hashes import SHA256

from hub.ledger import SqliteLedger
from node.daemon import verify_paired_decision
from shared.device_approval import device_id_for, verify_device_signature
from shared.schemas import ApprovalRequest
from shared.signing import canonical


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def _device():
    key = ec.generate_private_key(ec.SECP256R1())
    numbers = key.public_key().public_numbers()
    jwk = {"kty": "EC", "crv": "P-256", "x": _b64(numbers.x.to_bytes(32, "big")),
           "y": _b64(numbers.y.to_bytes(32, "big")), "ext": True}
    return key, {"device_id": device_id_for(jwk), "public_jwk": jwk}


def _sign(key, payload):
    der = key.sign(canonical(payload), ec.ECDSA(SHA256()))
    r, s = decode_dss_signature(der)
    return _b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))


def _approval(key, device, nonce="one-time-nonce-123"):
    payload = {"approval_id": "a1", "device_id": device["device_id"], "decision": "approved",
               "issued_at": time.time(), "limits": {}, "nonce": nonce, "reason": "Approved by owner"}
    return ApprovalRequest(approval_id="a1", job_id="j1", node_id="n1", node_name="Laptop",
                           image="python:3.12-slim", cpus=1, mem_gb=1, timeout_s=60,
                           code_sha256="0" * 64, expires_at=time.time() + 300, status="approved",
                           approver_device_id=device["device_id"], signed_decision=payload,
                           device_signature=_sign(key, payload))


def test_node_accepts_paired_signature_once_and_rejects_replay():
    key, device = _device()
    approval = _approval(key, device)
    used = set()
    assert verify_paired_decision(approval, device, used)[0]
    ok, reason = verify_paired_decision(approval, device, used)
    assert not ok and "replayed" in reason


def test_forged_approval_is_rejected_by_node():
    key, device = _device()
    attacker, _ = _device()
    approval = _approval(key, device).model_copy(update={"device_signature": ""})
    approval = approval.model_copy(update={"device_signature": _sign(attacker, approval.signed_decision)})
    ok, reason = verify_paired_decision(approval, device, set())
    assert not ok and "not made by the paired device" in reason
    assert not verify_device_signature(device["public_jwk"], approval.signed_decision, approval.device_signature)


def test_replayed_device_nonce_is_rejected_durably(tmp_path):
    ledger = SqliteLedger(str(tmp_path / "mesh.db"))
    assert ledger.consume_device_nonce("phone-1", "same-nonce")
    assert not ledger.consume_device_nonce("phone-1", "same-nonce")
    reopened = SqliteLedger(str(tmp_path / "mesh.db"))
    assert not reopened.consume_device_nonce("phone-1", "same-nonce")
