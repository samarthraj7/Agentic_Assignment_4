"""GitHub repository context pins non-empty branches and recognizes GitHub's empty-repo 404."""
from __future__ import annotations

import asyncio
import base64

import httpx

from hub.github import API, read_repo_context


def test_repo_context_pins_existing_branch_head():
    sha = "a" * 40

    def handle(request: httpx.Request):
        if request.url.path.endswith("/contents"):
            return httpx.Response(200, json=[
                {"name": "README.md", "url": f"{API}/readme"}, {"name": "app.py"},
            ])
        if request.url.path.endswith("/branches/main"):
            return httpx.Response(200, json={"commit": {"sha": sha}})
        if request.url.path == "/readme":
            return httpx.Response(200, json={"content": base64.b64encode(b"# Demo").decode()})
        return httpx.Response(404)

    async def scenario():
        async with httpx.AsyncClient(base_url=API, transport=httpx.MockTransport(handle)) as client:
            return await read_repo_context("owner/demo", client=client)

    context = asyncio.run(scenario())
    assert context == {"tree": ["README.md", "app.py"], "readme": "# Demo",
                       "empty": False, "base_sha": sha}


def test_repo_context_recognizes_empty_repository_404():
    async def scenario():
        transport = httpx.MockTransport(lambda _request: httpx.Response(
            404, json={"message": "This repository is empty."}))
        async with httpx.AsyncClient(base_url=API, transport=transport) as client:
            return await read_repo_context("owner/empty", client=client)

    assert asyncio.run(scenario()) == {"tree": [], "readme": "", "empty": True, "base_sha": None}
