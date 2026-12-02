"""LLM access for the coordinator's cloud agents (Planner, Reporter), with per-call token accounting.

Gemini is used when GEMINI_API_KEY is set (model: MESH_GEMINI_MODEL, default below; check it is current in
Google AI Studio). Every call is recorded in `usage` so the evaluation report can compute tokens and cost
per sweep. Tests inject FakeLLM.
"""
from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from typing import Protocol

from pydantic import BaseModel

DEFAULT_MODEL = "gemini-3.5-flash-lite"


class LLMCall(BaseModel):
    agent: str
    model: str
    provider: str = "unknown"
    location: str = "unknown"  # cloud | local | test
    prompt_tokens: int = 0
    output_tokens: int = 0
    latency_s: float = 0.0


class LLM(Protocol):
    model: str
    usage: list[LLMCall]

    def generate_json(self, agent: str, system: str, prompt: str, schema: dict) -> dict: ...


class GeminiLLM:
    def __init__(self, api_key: str | None = None, model: str | None = None):
        from google import genai
        self.client = genai.Client(api_key=api_key or os.environ["GEMINI_API_KEY"])
        self.model = model or os.environ.get("MESH_GEMINI_MODEL", DEFAULT_MODEL)
        self.usage: list[LLMCall] = []

    def generate_json(self, agent: str, system: str, prompt: str, schema: dict) -> dict:
        from google.genai import types
        start = time.time()
        response = self.client.models.generate_content(
            model=self.model, contents=prompt,
            config=types.GenerateContentConfig(system_instruction=system, temperature=0.2,
                                               response_mime_type="application/json",
                                               response_json_schema=schema))
        meta = response.usage_metadata
        self.usage.append(LLMCall(agent=agent, model=self.model, provider="gemini", location="cloud",
                                  prompt_tokens=(meta.prompt_token_count or 0) if meta else 0,
                                  output_tokens=(meta.candidates_token_count or 0) if meta else 0,
                                  latency_s=round(time.time() - start, 3)))
        return json.loads(response.text)


class FakeLLM:
    """Scripted responses for tests: each call pops the next reply (dict, or a function of the prompt)."""
    def __init__(self, replies: list[dict | Callable[[str], dict]]):
        self.replies, self.model, self.usage, self.prompts, self.schemas = list(replies), "fake", [], [], []

    def generate_json(self, agent: str, system: str, prompt: str, schema: dict) -> dict:
        self.prompts.append(prompt)
        self.schemas.append(schema)
        reply = self.replies.pop(0)
        self.usage.append(LLMCall(agent=agent, model="fake", provider="fake", location="test",
                                  prompt_tokens=len(prompt) // 4, output_tokens=50))
        return reply(prompt) if callable(reply) else reply


def default_llm() -> LLM | None:
    return GeminiLLM() if os.environ.get("GEMINI_API_KEY") else None
