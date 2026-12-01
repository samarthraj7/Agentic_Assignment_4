"""Signed Agent Cards: unit checks plus fetching the real card through the hub relay."""
import asyncio

import httpx
import pytest
from a2a.client import ClientConfig, create_client
from a2a.types import AgentCard
from a2a.utils.signing import SignatureVerificationError
from google.protobuf.json_format import ParseDict

from node.agent_card import build_agent_card, detect_capabilities
from node.daemon import NodeDaemon
from shared.card_trust import card_verifier, sign_card
from shared.signing import load_or_create_key, node_id_for, public_b64
from tests.test_e2e import hub  # noqa: F401  (pytest fixture)

CARD_PATH = "/.well-known/agent-card.json"


def _identity(tmp_path, name):
    key = load_or_create_key(tmp_path / f"{name}.pem")
    pub = public_b64(key)
    return key, pub, node_id_for(pub)


def _signed_card(key, node_id):
    return sign_card(build_agent_card("t", f"http://hub/nodes/{node_id}/a2a", detect_capabilities()), key, node_id)


def test_signed_card_verifies_and_resigning_does_not_stack(tmp_path):
    key, pub, node_id = _identity(tmp_path, "a")
    card = _signed_card(key, node_id)
    card_verifier(node_id, pub)(card)
    assert len(sign_card(card, key, node_id).signatures) == 1


def test_tampered_unsigned_and_foreign_cards_rejected(tmp_path):
    key_a, pub_a, id_a = _identity(tmp_path, "a")
    key_b, pub_b, id_b = _identity(tmp_path, "b")
    verify_a = card_verifier(id_a, pub_a)

    tampered = _signed_card(key_a, id_a)
    tampered.supported_interfaces[0].url = "http://attacker/a2a"  # redirect traffic
    with pytest.raises(SignatureVerificationError):
        verify_a(tampered)

    unsigned = build_agent_card("t", f"http://hub/nodes/{id_a}/a2a", detect_capabilities())
    with pytest.raises(SignatureVerificationError):
        verify_a(unsigned)

    # A hub serving node B's validly signed card when we asked for node A.
    with pytest.raises(SignatureVerificationError):
        verify_a(_signed_card(key_b, id_b))


def test_verifier_rejects_key_that_does_not_hash_to_node_id(tmp_path):
    _, _, id_a = _identity(tmp_path, "a")
    _, pub_b, _ = _identity(tmp_path, "b")
    with pytest.raises(ValueError):
        card_verifier(id_a, pub_b)  # compromised hub substitutes its own key


def test_card_is_relayed_signed_and_tampering_in_transit_is_refused(hub, tmp_path):  # noqa: F811
    async def scenario():
        daemon = NodeDaemon(hub, "card-node", tmp_path / "node")
        task = asyncio.create_task(daemon.run())
        try:
            async with httpx.AsyncClient() as h:
                for _ in range(100):
                    nodes = (await h.get(f"{hub}/nodes")).json()
                    if nodes and nodes[0]["online"]:
                        break
                    await asyncio.sleep(0.1)
                pub = nodes[0]["public_key"]

                # 1. The card really comes through the relay, signed by the node.
                url = f"{hub}/nodes/{daemon.node_id}"
                raw = (await h.get(url + CARD_PATH)).json()
                assert raw["signatures"], "relayed card must carry a signature"
                card = ParseDict(raw, AgentCard(), ignore_unknown_fields=True)
                card_verifier(daemon.node_id, pub)(card)
                assert card.supported_interfaces[0].url == f"{url}/a2a"

                # 2. The SDK client accepts it with our verifier.
                await create_client(url, client_config=ClientConfig(httpx_client=h),
                                    signature_verifier=card_verifier(daemon.node_id, pub))

            # 3. A man-in-the-middle relay that rewrites the card is refused by the client.
            async def rewrite(request: httpx.Request) -> httpx.Response:
                async with httpx.AsyncClient() as real:
                    resp = await real.send(request)
                    if request.url.path.endswith(CARD_PATH):
                        body = resp.json()
                        body["supportedInterfaces"][0]["url"] = "http://attacker.example/a2a"
                        return httpx.Response(200, json=body)
                    return resp

            async with httpx.AsyncClient(transport=httpx.MockTransport(rewrite)) as evil:
                with pytest.raises(SignatureVerificationError):
                    await create_client(url, client_config=ClientConfig(httpx_client=evil),
                                        signature_verifier=card_verifier(daemon.node_id, pub))
        finally:
            task.cancel()

    asyncio.run(scenario())
