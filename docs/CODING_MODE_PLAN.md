# Coding mode: plan

Status: approved to build, not built yet. Written 2026-12-04.

Demo repository: https://github.com/samarthraj7/Agentic_project_test_1 (public, **empty**: no commits or
branches yet; collaborators: samarthraj7, RheshaVinod).

## 1. What it does

A team gives ExperimentMesh a coding goal and a GitHub repository. Gemini splits the goal into ordered tasks.
Each teammate's laptop runs its own coding agent (Claude Code or Codex). Tasks go to the laptops one after
another: each laptop pulls the latest code, its agent does the task, the laptop runs the tests, commits, pushes,
and hands the repository on to the next laptop. Everyone watches the chain on the website.

```
goal + repo ──► Gemini Planner ──► task chain ──► person approves
                                       │
   laptop A (Claude Code): pull → agent works → tests → Guardian → commit + push ─┐
                                                                                   ▼
   laptop B (Codex):       pull A's commit → agent works → tests → Guardian → commit + push ─┐
                                                                                              ▼
   laptop C (any):         check out the final commit → run all tests (independent check) → report
```

This keeps the existing ML sweep mode. Both modes share the hub, A2A, signed identities, approvals, the Guardian,
the kill switch, cross-laptop checking, the ledger and the website.

## 1a. Connecting Claude Code or Codex on each laptop

Every laptop connects its own coding agent from the command line, after its node is set up:

```bash
.venv/bin/python -m cli.mesh agent check
```
Lists the agents found on this laptop (`claude`, `codex`), their versions, whether each is signed in, and whether
`git` can push to GitHub (`gh auth status`). Nothing is sent anywhere.

```bash
.venv/bin/python -m cli.mesh agent connect claude --repo samarthraj7/Agentic_project_test_1
.venv/bin/python -m cli.mesh agent connect codex  --repo samarthraj7/Agentic_project_test_1
```
Turns on coding for this laptop by writing to its own `~/.experimentmesh/grant.json`: `coding: true`, the agent in
`coding_agents`, the repository in `allowed_repos`. It runs a free check first (`--version`, sign-in status) and
refuses if the agent is missing or signed out, printing how to fix it (`claude` then `/login`; `codex login`).
The running node picks the change up within a few seconds (it re-reads the grant, as it already does for the
owner's limits) and announces the agent in its signed Agent Card and telemetry. No restart needed.

```bash
.venv/bin/python -m cli.mesh agent disconnect claude     # or codex; removes it from coding_agents
.venv/bin/python -m cli.mesh agent test claude           # optional: one tiny real call (costs a few cents)
```

The website shows the same thing per laptop: the Setup guide gets a step 5 "Connect a coding agent" with these
commands filled in for the chosen repository, and each laptop's card ticks "Claude Code connected" or
"Codex connected" when the node reports it. My computers shows the agents and a Disconnect button (owner token).

Only the laptop owner can connect an agent: the setting lives in their local `grant.json`, never on the hub.

## 2. What happens, step by step

1. **Connect.** Each laptop starts its node as today, then connects its agent with `mesh agent connect`
   (section 1a). The node announces it in its signed Agent Card and telemetry:
   `coding_agents: ["claude-code"]`. The website shows the agent on each laptop.
2. **Goal.** On the website, Coding mode asks for the goal, the repository (`owner/name`), the base branch, and
   the GitHub IDs of everyone taking part (already built: `hub/github.py`).
3. **Plan.** The hub reads the repository's file tree and README (top level only, as untrusted text) and Gemini
   returns a `CodingPlan`: 2–8 ordered tasks, each with a title, instructions, the files it may touch, and an
   acceptance check (a test command, for example `pytest tests/test_auth.py`). Code validates the plan as it does
   sweep plans: known repo, sane test commands from an allowlist (`pytest`, `npm test`, `go test`, ...), at most
   8 tasks, no task asking for secrets or network. Invalid output is sent back once, then rejected.
   **Empty repository** (the demo repo today): the plan starts with a task 0, "set up the project", which
   creates `main` with a README stating the goal, a `.gitignore`, the chosen language's project skeleton and an
   empty test suite, so later tasks have tests to run. Task 0 is pushed to `main` (there is nothing to open a
   pull request against yet); every later task goes to the run branch as usual.
4. **Approve.** A person reviews the chain on the website (task order, which laptop and agent gets each one),
   edits or asks Gemini for changes, and approves. Nothing runs before this (LangGraph `interrupt()`, as today).
5. **Run a task** (on laptop A, over A2A, as a new `CodingTask` message):
   1. The **owner of laptop A approves** this task on their own laptop or in the Approvals inbox (on by default
      for coding: their files and git identity are involved).
   2. The node prepares the workspace `~/.experimentmesh/workspaces/<owner>__<repo>`: clone once, then
      `git fetch`, check out the run's branch `mesh/<plan-id>`, and confirm HEAD is the commit the previous
      laptop pushed (the hub sends the expected SHA; a mismatch stops the task).
   3. It runs the local agent headless in that folder, with a time and spend limit:
      - Claude Code: `claude -p "<task prompt>" --output-format stream-json --verbose --permission-mode acceptEdits
        --allowedTools "Read Edit Write Glob Grep Bash(pytest:*)" --disallowedTools "Bash(git push:*) WebFetch WebSearch"
        --max-budget-usd 2 --no-session-persistence` (working directory = workspace)
      - Codex: `codex exec --cd <workspace> --sandbox workspace-write --json --ephemeral -o <last-message file> "<task prompt>"`
      The agent edits files only. The node, not the agent, runs git.
   4. The node runs the task's acceptance check. If it fails, the agent gets one more try with the failure output.
   5. **Guardian code check** on the diff before anything is pushed: tests pass; no secrets (existing scan);
      size limits; only files inside the repo; flags deleted or weakened tests, changes to CI or `.github/`,
      and new network calls. A failure means no push.
   6. Commit with the owner's own git identity, message `task 2/4: <title>` plus trailers
      `Mesh-Plan: <id>` and `Mesh-Agent: claude-code`. Push the branch. Report the commit SHA, test output, the
      Guardian note (signed), the agent's cost/tokens, and a short log to the hub.
6. **Hand off.** The coordinator sends task 2 to the next laptop with the new SHA, and so on. Laptops alternate
   by default (A, B, A, ...); the plan can pin a task to a laptop or an agent type.
7. **Independent check.** A laptop that did not write the last task checks out the final commit and runs the
   full test suite inside the existing Docker sandbox (no network). This is the coding version of today's
   cross-laptop verification.
8. **Finish.** The website shows the chain with every commit linked. A person can open a pull request from the
   branch to the base branch with one click (`gh pr create`, run by the hub's GitHub token or the initiator's
   laptop), so nothing lands on `main` without review.

## 3. Self-correction (what the coordinator does on its own)

| Situation | Action |
|---|---|
| Acceptance check fails | the same agent retries once with the failure output |
| Still failing | reassign the task to another laptop (and the other agent type if one exists) |
| Laptop goes offline mid-task | reassign; the branch is unchanged because nothing was pushed |
| Guardian rejects the diff | discard the change, record why, retry once with the reason, then stop for a person |
| Final independent check fails | mark the run failed, show which tests fail, offer "add a fix task" |
| Owner denies a task | reassign to another laptop, or stop for a person if none is left |

## 4. Safety

Coding agents run outside the Docker sandbox, on the owner's machine, so the boundaries move:

- **Owner consent:** coding needs `coding: true` in the laptop's `grant.json`, an allowlist of repositories
  (`allowed_repos`), and per-task approval (on by default). The kill switch stops the agent process.
- **Limited agent permissions:** Claude Code with `acceptEdits` and an allowlist of tools (no web, no git push);
  Codex with `--sandbox workspace-write` (writes only inside the workspace, no network by default).
- **The node owns git:** only the node commits and pushes, only to `mesh/<plan-id>` on an allowed repository,
  and never force-pushes.
- **Untrusted inputs:** repository files, the README and previous commits can contain injected instructions.
  The task prompt says so, the Guardian checks the diff regardless of what the agent claims, and the final
  check runs in the sandbox.
- **Limits:** time limit per task, spend limit per task (`--max-budget-usd` for Claude Code), maximum diff size.
- **Audit:** every task, approval, commit SHA and push goes into the hash-chained audit log.

## 5. Code changes

| Area | File | Change |
|---|---|---|
| Contracts | `shared/schemas.py` | `CodingTask`, `CodingResult`, `CodingPlan`; `Grant.coding`, `Grant.allowed_repos` |
| Laptop | `node/coding/agents.py` (new) | detect agents and sign-in state; run Claude Code or Codex headless; parse output, cost and tokens |
| Laptop | `cli/mesh.py` | `mesh agent check / connect / disconnect / test` (section 1a) |
| Laptop | `node/daemon.py` | re-read `grant.json` for coding settings; report `coding_agents` in telemetry |
| Laptop | `node/coding/workspace.py` (new) | clone / fetch / check expected SHA / commit / push to the run branch |
| Laptop | `node/guardian/code_check.py` (new) | diff checks listed in section 2 |
| Laptop | `node/a2a_server.py`, `node/agent_card.py` | route `CodingTask` messages; advertise coding agents |
| Coordinator | `coordinator/coding_planner.py` (new) | Gemini prompt, schema and validation for `CodingPlan` |
| Coordinator | `coordinator/chain.py` (new) | ordered hand-off, retries, reassignment, final check |
| Coordinator | `coordinator/graph.py` | plan → approve → chain → report for coding plans |
| Hub | `hub/app.py` | coding plan endpoints; chain events for the live view |
| Website | `hub/web.py` | Coding mode form; task chain view (laptop, agent, status, live log, commit links); Setup step for agents |
| Tests | `tests/test_coding_*.py` | fake `claude`/`codex` scripts that edit files deterministically, a local bare git repo as the remote, two node daemons: hand-off, retry, reassign, Guardian blocks, SHA mismatch, injection |
| Evaluation | `evals/coding.py`, `examples/coding-demo/` | a small demo repository with 3–4 tasks and hidden tests; measures task success, retries, hand-off time, cost; a seventh attack: a README telling the agent to exfiltrate a key or push elsewhere |

## 6. Milestones

1. **Laptop runs one coding task** (`mesh agent` commands, agent runner, workspace, commit and push, empty-repo
   setup task, fake-agent tests). Demo: connect Claude Code on one laptop, send one task from the terminal; a
   commit appears in the demo repository.
2. **Chain across laptops** (coordinator hand-off, retries, reassignment, final check, hub endpoints). Demo:
   a 3-task chain over both laptops with fake agents, then with real Claude Code and Codex.
3. **Gemini plan and approval** (coding planner, validation, LangGraph wiring).
4. **Website** (Coding mode form, chain view, Setup step for agents).
5. **Safety and evaluation** (grant fields, per-task approval, Guardian code check, attack 7, demo-repo eval),
   then the README capability map and the evaluation report.

Milestones 1–2 are the core; 3–5 make it usable and gradeable. Expect about two focused sessions.

## 7. Decisions (settled)

1. **Demo repository:** `samarthraj7/Agentic_project_test_1`. It is empty, so task 0 sets up the project on `main`.
2. **Where commits go:** after task 0, a branch per run (`mesh/<plan-id>`) and a pull request at the end.
3. **Per-task owner approval:** on by default.
4. **Spend limit per task:** USD 2 for Claude Code (`--max-budget-usd`); Codex has no spend flag, so the time limit
   (default 15 minutes per task) applies.
5. **Who pushes:** each laptop pushes with its owner's own GitHub sign-in (`gh auth login`); no shared GitHub token
   is stored on the hub for pushing. The hub only needs `GITHUB_TOKEN` to open the final pull request (optional;
   otherwise the initiator's laptop runs `gh pr create`).
