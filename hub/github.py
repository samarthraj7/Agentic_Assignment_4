"""GitHub link for coding projects: collaborators' GitHub IDs are required, checked, and the approved report is
committed to the project's repository.

A coding project (detected from the goal, or chosen explicitly) cannot be planned without a repository and the
GitHub usernames of everyone whose machine works on it. With `GITHUB_TOKEN` set on the hub, the repository and
every username are checked against the GitHub API (the user must be a collaborator on the repository); without a
token only the format is checked and the link is marked unverified. The report is committed only when a person
presses "Commit report" after the sweep finished (the initiator approves the final result before it is committed).
"""
from __future__ import annotations

import base64
import os
import re
from urllib.parse import quote

import httpx

API = "https://api.github.com"
USER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$")
REPO_RE = re.compile(r"^[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}$")
CODING_HINTS = re.compile(r"\b(repo|repository|github|git|commit|pull request|PR|codebase|refactor|unit tests?|"
                          r"bug ?fix|code review)\b", re.IGNORECASE)
MAX_COLLABORATORS = 10


def looks_like_coding(goal: str) -> bool:
    return bool(CODING_HINTS.search(goal))


def _headers(token: str | None) -> dict:
    h = {"accept": "application/vnd.github+json", "x-github-api-version": "2022-11-28",
         "user-agent": "experimentmesh-hub"}
    return {**h, "authorization": f"Bearer {token}"} if token else h


def parse_link(body: dict) -> dict | None:
    """Normalise the request's `github` field; raises ValueError on malformed input."""
    raw = body.get("github")
    if not raw:
        return None
    if not isinstance(raw, dict):
        raise ValueError("github must be an object with repo and collaborators")
    repo = str(raw.get("repo", "")).strip().removeprefix("https://github.com/").removesuffix(".git").strip("/")
    users = raw.get("collaborators", [])
    if isinstance(users, str):
        users = re.split(r"[\s,]+", users)
    users = list(dict.fromkeys(str(u).strip().lstrip("@") for u in users if str(u).strip()))
    if not REPO_RE.match(repo):
        raise ValueError(f"GitHub repository must look like owner/name, got {repo!r}")
    if not users:
        raise ValueError("add the GitHub username of every collaborator on this coding project")
    if len(users) > MAX_COLLABORATORS:
        raise ValueError(f"at most {MAX_COLLABORATORS} collaborators")
    if bad := [u for u in users if not USER_RE.match(u)]:
        raise ValueError(f"not valid GitHub usernames: {', '.join(bad)}")
    return {"repo": repo, "collaborators": users}


async def verify_link(link: dict, token: str | None = None, client: httpx.AsyncClient | None = None) -> dict:
    """Check the repo and each collaborator. Returns the link with `verified` and `problems`."""
    token = token if token is not None else os.environ.get("GITHUB_TOKEN")
    if not token:
        return {**link, "verified": False, "problems": ["GITHUB_TOKEN not set on the hub: format checked only"]}
    own = client is None
    client = client or httpx.AsyncClient(base_url=API, headers=_headers(token), timeout=10)
    problems: list[str] = []
    try:
        repo = await client.get(f"/repos/{link['repo']}")
        if repo.status_code != 200:
            problems.append(f"repository {link['repo']} is not reachable with the hub's token ({repo.status_code})")
        else:
            for user in link["collaborators"]:
                r = await client.get(f"/repos/{link['repo']}/collaborators/{user}")
                if r.status_code != 204:
                    problems.append(f"{user} is not a collaborator on {link['repo']}")
    finally:
        if own:
            await client.aclose()
    if problems:
        raise ValueError("; ".join(problems))
    return {**link, "verified": True, "problems": []}


async def read_repo_context(repo: str, base_branch: str = "main", token: str | None = None,
                            client: httpx.AsyncClient | None = None) -> dict:
    """Read only the top-level tree and README; both are passed to Gemini as untrusted text."""
    token = token if token is not None else os.environ.get("GITHUB_TOKEN")
    own = client is None
    client = client or httpx.AsyncClient(base_url=API, headers=_headers(token), timeout=15)
    try:
        response = await client.get(f"/repos/{repo}/contents", params={"ref": base_branch})
        message = ""
        if response.status_code == 404:
            try:
                message = str(response.json().get("message", ""))
            except (TypeError, ValueError):
                pass
        if response.status_code == 409 or (response.status_code == 404 and "empty" in message.lower()):
            return {"tree": [], "readme": "", "empty": True, "base_sha": None}
        if response.status_code != 200:
            raise ValueError(f"cannot read {repo} branch {base_branch} ({response.status_code})")
        entries = response.json()
        branch = await client.get(f"/repos/{repo}/branches/{quote(base_branch, safe='')}")
        if branch.status_code != 200:
            raise ValueError(f"cannot pin {repo} branch {base_branch} ({branch.status_code})")
        base_sha = str((branch.json().get("commit") or {}).get("sha", ""))
        if not re.fullmatch(r"[0-9a-f]{40}", base_sha):
            raise ValueError(f"GitHub returned an invalid commit SHA for {repo} branch {base_branch}")
        tree = [str(item.get("name", "")) for item in entries if isinstance(item, dict)]
        readme = ""
        readme_item = next((item for item in entries if str(item.get("name", "")).lower().startswith("readme")), None)
        if readme_item:
            raw = await client.get(readme_item["url"])
            if raw.status_code == 200:
                readme = base64.b64decode(raw.json().get("content", "")).decode("utf-8", errors="replace")
        return {"tree": tree, "readme": readme[:12_000], "empty": False, "base_sha": base_sha}
    finally:
        if own:
            await client.aclose()


def report_markdown(record: dict) -> str:
    plan = record.get("plan") or {}
    link = record.get("github") or {}
    lines = [f"# ExperimentMesh report: {record.get('goal', '')}", "",
             f"- Experiment: `{record.get('thread_id')}` ({record.get('job_name')})",
             f"- Objective: `{plan.get('objective')}` · plan source: {plan.get('source')}",
             f"- Collaborators: {', '.join('@' + u for u in link.get('collaborators', []))}", "",
             "## Result", "", record.get("report", ""), "", "## Settings tried", ""]
    lines += [f"- `{c}`" for c in plan.get("configs", [])]
    return "\n".join(lines) + "\n"


async def commit_report(record: dict, token: str | None = None, client: httpx.AsyncClient | None = None) -> dict:
    token = token if token is not None else os.environ.get("GITHUB_TOKEN")
    if not token:
        raise RuntimeError("GITHUB_TOKEN is not set on the hub, so it cannot commit to GitHub")
    link = record["github"]
    path = f"experimentmesh/reports/{record['thread_id']}.md"
    own = client is None
    client = client or httpx.AsyncClient(base_url=API, headers=_headers(token), timeout=15)
    try:
        existing = await client.get(f"/repos/{link['repo']}/contents/{path}")
        body = {"message": f"ExperimentMesh report: {record.get('goal', '')[:60]}",
                "content": base64.b64encode(report_markdown(record).encode()).decode()}
        if existing.status_code == 200:
            body["sha"] = existing.json()["sha"]
        r = await client.put(f"/repos/{link['repo']}/contents/{path}", json=body)
        if r.status_code not in (200, 201):
            raise RuntimeError(f"GitHub refused the commit ({r.status_code}): {r.text[:200]}")
        data = r.json()
    finally:
        if own:
            await client.aclose()
    return {"path": path, "commit_sha": data["commit"]["sha"], "url": data["content"]["html_url"]}
