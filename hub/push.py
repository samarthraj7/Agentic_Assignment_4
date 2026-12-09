"""Web Push adapter. Keys stay in environment/Secret Manager and are never persisted in the ledger."""
from __future__ import annotations

import json
import os


class PushSender:
    def __init__(self, private_key: str = "", public_key: str = "", subject: str = "mailto:mesh@example.invalid"):
        self.private_key, self.public_key, self.subject = private_key, public_key, subject

    @classmethod
    def from_env(cls) -> "PushSender":
        return cls(os.environ.get("MESH_VAPID_PRIVATE_KEY", ""), os.environ.get("MESH_VAPID_PUBLIC_KEY", ""),
                   os.environ.get("MESH_VAPID_SUBJECT", "mailto:mesh@example.invalid"))

    @property
    def available(self) -> bool:
        return bool(self.private_key and self.public_key)

    def send(self, subscription: dict, payload: dict) -> None:
        if not self.available:
            return
        from pywebpush import webpush
        webpush(subscription_info=subscription, data=json.dumps(payload), vapid_private_key=self.private_key,
                vapid_claims={"sub": self.subject}, ttl=900)
