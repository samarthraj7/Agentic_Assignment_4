"""Signed A2A Agent Cards (A2A v1.0 `AgentCard.signatures`, JWS over the JCS-canonical card).

Each node signs its card with its Ed25519 node key (alg EdDSA, kid = node_id). Clients verify the card they
fetch through the hub relay against that node's public key. Because node_id = sha256(pubkey), a compromised
hub cannot swap in its own key or serve another node's card: the key must hash to the node_id being called,
and the signature's kid must equal that node_id.
"""
from __future__ import annotations

import base64
from collections.abc import Callable

from a2a.types import AgentCard
from a2a.utils.signing import create_agent_card_signer, create_signature_verifier
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from jwt.exceptions import InvalidKeyError

from shared.signing import node_id_for

ALGORITHM = "EdDSA"


def sign_card(card: AgentCard, key: Ed25519PrivateKey, node_id: str) -> AgentCard:
    del card.signatures[:]  # re-signing replaces, never stacks, signatures
    return create_agent_card_signer(key, {"kid": node_id, "alg": ALGORITHM, "typ": "JOSE"})(card)


def card_verifier(expected_node_id: str, public_key_b64: str) -> Callable[[AgentCard], None]:
    """Verifier for `create_client(signature_verifier=...)`. Raises SignatureVerificationError on failure."""
    if node_id_for(public_key_b64) != expected_node_id:
        raise ValueError(f"public key does not belong to node {expected_node_id}")
    public_key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64))

    def key_provider(kid: str | None, _jku: str | None) -> Ed25519PublicKey:
        if kid != expected_node_id:
            raise InvalidKeyError(f"card signed by {kid!r}, expected {expected_node_id!r}")
        return public_key

    return create_signature_verifier(key_provider, algorithms=[ALGORITHM])
