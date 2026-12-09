# ExperimentMesh

Agents that plan ML experiments and **split the work by each machine's hardware and live CPU/GPU load** across
teammates' laptops and GPU boxes. A **Guardian agent on every device** checks each task before it runs and its
output after. Users work through our own **installable web app**: Mesh Chat planning, live sweep view, signed
phone approvals, Web Push, and node controls. CSCI 599 Assignment 4 capstone.

- Full design: [PROPOSAL.md](PROPOSAL.md)
- Diagrams (use case, flows, build plan): [docs/DIAGRAMS.md](docs/DIAGRAMS.md)
- Grading checklist: [To_do_to_check.md](To_do_to_check.md)

**Status: core demo implemented and Docker-tested.** One job travels end to end:
1. the CLI sends it over A2A through the hub relay;
2. the node checks the owner's grant;
3. the job runs in the Docker sandbox, with metrics streaming back live;
4. a signed RunResult lands in the durable ledger.

Nodes now also send signed live-load telemetry. `mesh-sim` launches three real node daemons with controlled CPU,
busy-owner and simulated-GPU profiles. The hub's hardware-aware Scheduler returns an explainable fit-score decision:
GPU work goes to the GPU profile, small CPU work goes to the idle CPU, and the busy-owner node is skipped.
The coordinator can now plan a multi-job sweep, account for the assignments already queued on each node, dispatch
the jobs concurrently over A2A, stream their metrics, and collect one sweep outcome.
Every valid job now passes through a deterministic on-device Guardian pre-check. Owner grants, live-memory fit,
prohibited Python imports/calls and simulated batch limits produce a signed `VerificationNote`. An oversized batch
enters A2A's `input-required` state; the coordinator applies the suggested limit and retries it once.
After execution, the Guardian validates exit status and metric ranges, compares the final logged loss with
`result.json`, filters secrets and oversized or unsafe outputs, and records SHA-256 artifact metadata. Both the pre-
and post-run notes are signed on the node; failed post-checks change the run to `failed` and withhold artifact metadata.
For owner-controlled nodes, a grant can now require human approval. The node creates a signed request, moves the A2A
task to `input-required`, and waits. The hub's web inbox accepts an owner token before pairing, or a cryptographic
decision from the paired phone, to approve, deny, or reduce CPU, RAM, and timeout limits; only then does the node
continue. Approval records and phone subscriptions survive hub restarts in SQLite or Firestore.
The web app now has a live sweep view backed by persisted structured events and SSE. It shows job-to-node assignments,
scheduler reasoning, node telemetry, live metric curves, corrections, approvals, and Guardian pre/post verdicts.
Mesh Chat accepts a goal, calls the guarded LangGraph/Gemini Planner, displays its validated grid, supports approval or
reject-with-feedback, runs approved sweeps in the background, and persists the final report in SQLite or Firestore.
The dashboard adds a guided three-step launcher, quick demo prompts, live node-readiness status, responsive layouts,
and clear plan, approval, Guardian, verification, and report states.

The coordinator enforces a sweep-wide job-seconds budget, and Guardian flags sustained CPU work that emits no
training metrics. Owners pair a phone with a one-time `mesh join` QR code; the phone signs decisions and the laptop
independently rejects forged or replayed approvals.
The hub is live on Cloud Run with Firestore, and a pending approval has survived a real revision replacement.

## Layout
```
shared/   schemas.py (wire contracts) · signing.py (Ed25519 node identity)
node/     daemon.py · a2a_server.py · agent_card.py · policy/grants.py · executor/sandbox.py
          guardian/{precheck,postcheck}.py (local checks and signed verdicts)
hub/      app.py (registry, approvals, ledger API, A2A relay) · web.py · ledger.py (SQLite | Firestore)
coordinator/ scheduler.py (fit score) · sweep.py (plan, concurrent A2A dispatch, collect)
sim/      mesh_sim.py · controlled node profiles · three-node scenario
cli/      mesh.py (nodes, runs, submit)
jobs/     smoke/ (stdlib test job) · fashion_mnist/ (PyTorch CPU) · Dockerfile.torch-cpu
deploy/   docker-compose.yml · Dockerfile.hub · node.env.example
tests/    test_core.py · test_sandbox.py · test_e2e.py
```

## Setup
```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
```
Install Docker (Docker Desktop or colima) on every node so jobs run in the sandbox.
Without Docker, nodes refuse jobs unless `MESH_ALLOW_UNSANDBOXED=1` is set. That flag is dev only and gives no isolation.

## Run (one laptop)
```bash
# 1. hub (local topology: Docker + SQLite volume) — or without Docker:
#    MESH_DB=mesh.db .venv/bin/uvicorn hub.app:create_app --factory --port 8080
docker compose -f deploy/docker-compose.yml up -d
# 2. node (writes ~/.experimentmesh/{node_key.pem,grant.json} on first run; edit grant.json to set limits)
HUB_URL=http://127.0.0.1:8080 NODE_NAME=me .venv/bin/python -m node.daemon
# 3. client
.venv/bin/python -m cli.mesh nodes
.venv/bin/python -m cli.mesh submit jobs/smoke --params '{"lr": 0.3, "epochs": 5}'
.venv/bin/python -m cli.mesh runs
```

## Run the three-node simulator
The profiles are explicitly simulated; they exercise real signed registration, WebSocket tunnels, telemetry, and
scheduling, but a simulated GPU does not provide CUDA compute.

The resilience profiles also cover slow, crash, sleep-at-40%, and offline-then-back behavior. Jobs declare dataset
paths and runtime estimates in `job.json`; Guardian verifies the data inside the offline image, checks the estimate
against current load, and compares measured container CPU/RAM with the declared limits afterward. Active sweeps poll
node load and cancel/reassign work when an owner becomes active, the node is paused, or CPU reaches 95%.

```bash
# terminal 1: start the hub
MESH_DB=mesh.db .venv/bin/uvicorn hub.app:create_app --factory --port 8080

# terminal 2: start idle CPU, busy CPU, and simulated GPU node daemons
.venv/bin/python -m sim.mesh_sim sim/scenarios/three-nodes.json

# terminal 3: inspect nodes and request an explainable scheduling decision
.venv/bin/python -m cli.mesh nodes
curl -s http://127.0.0.1:8080/schedule \
  -H 'content-type: application/json' \
  -d '{"needs_gpu":true,"est_ram_gb":4,"est_compute":"large"}'

# run four jobs; virtual queue load spreads them across eligible nodes
.venv/bin/python -m cli.mesh sweep jobs/smoke \
  --configs '[{"lr":0.1},{"lr":0.2},{"lr":0.3},{"lr":0.4}]' \
  --profile '{"needs_gpu":false,"est_ram_gb":1,"est_compute":"small"}'

# separate correction scenario: batch_size 512 is downsized to 64 and retried
.venv/bin/python -m sim.mesh_sim sim/scenarios/guardian-correction.json
.venv/bin/python -m cli.mesh sweep jobs/smoke \
  --configs '[{"batch_size":512,"epochs":1}]'
```

**Two laptops:** run the hub where both can reach it (Cloud Run, or one laptop on the same Wi-Fi), then point each node's `HUB_URL` at it.
Nodes only make outbound connections, so home routers need no port forwarding.

## LLM-planned sweep (LangGraph + Gemini)
```bash
export GEMINI_API_KEY=...            # from Google AI Studio; without it the Planner uses a labelled fallback
# optional: MESH_GEMINI_MODEL (default gemini-3.5-flash-lite), MESH_GRAPH_DB (default ~/.experimentmesh/coordinator.db)
.venv/bin/python -m cli.mesh plan "find the learning rate that minimises loss" jobs/smoke
#   shows the plan → y runs it · n cancels · any other text is feedback the Planner revises from
.venv/bin/python -m cli.mesh plan --thread <id>   # resume a pending approval, e.g. after a restart
```
Set `MESH_HUB_TOKEN` (same value on hub and coordinator) whenever the hub is not on localhost.
The `gemini-3.5-flash-lite` structured-output route was verified against the real API on December 2, 2026;
the smoke call recorded provider `gemini`, location `cloud`, token usage, and latency without exposing the key.
The same workflow is available in **Mesh Chat** at the hub URL. Select a built-in job, enter a goal, review the
validated plan, then start it or send feedback for a revision. If `MESH_HUB_TOKEN` is configured, enter it in the
Mesh Chat token field; it is held in browser session storage, not written to the ledger.

## Coding projects: GitHub IDs and report commits
If a goal reads like a coding task (repo, commit, unit tests, refactor …) or **Coding project** is selected, Mesh Chat
asks for the GitHub repository (`owner/name`) and the GitHub username of every collaborator, and the hub refuses
to plan without them. With `GITHUB_TOKEN` set on the hub (a fine-grained token with *Contents: read and write* on
that repository) each username must be a collaborator on the repository; without it only the format is checked and
the plan says "IDs not checked". After the sweep finishes, **Commit report to GitHub** is the initiator's approval
of the final result: only then is `experimentmesh/reports/<id>.md` committed and the commit recorded in the audit log.

## Connect Claude Code (MCP)
```bash
claude mcp add experimentmesh -e HUB_URL=https://<hub> -e MESH_HUB_TOKEN=<access key> -- \
  "$PWD/.venv/bin/python" -m cli.mcp_server
```
Tools: `list_computers`, `list_workloads`, `create_plan`, `get_plan`, `list_experiments`, `experiment_status`
(which job runs on which computer, its step and latest metric). There is deliberately no approve tool: Claude Code
can propose a plan, and a person approves it in the web app at the returned link.

## Optional local Ollama Guardian
The deterministic Guardian always runs. To add a private local-LLM scan of code comments and text, start Ollama and
configure a model already installed on the node:
```bash
ollama serve
export MESH_OLLAMA_ENABLED=1
export MESH_OLLAMA_MODEL=gemma4:e2b       # or another local model from `ollama list`
# optional: MESH_OLLAMA_URL (default http://127.0.0.1:11434), MESH_OLLAMA_TIMEOUT (default 3 seconds)
.venv/bin/python -m node.daemon
```
Every pre-check records `ollama/local` with model and latency, or an explicit `rules-only` fallback when Ollama is
disabled, unavailable, or returns invalid JSON. The model may add a rejection but cannot override grants, AST rules,
resource checks, Docker isolation, or post-checks. Gemini Planner calls record `gemini/cloud` separately.

## Require owner approval
Set these fields in the node's `grant.json`, restart the node, and open the hub URL in a browser:
```json
{
  "require_approval": true,
  "approval_token": "choose-a-long-owner-only-token"
}
```
Submitting a job now pauses at `input-required`. The Approvals inbox shows its image, resource request, and code hash.
Before pairing, the owner token is sent only with the decision and is stored by the hub only as a SHA-256 verifier.
Use HTTPS when the hub is not on localhost.

### Pair a phone and enable approval notifications

With the node daemon online, run this from the same laptop and scan the one-time QR code with the owner's phone:

```bash
HUB_URL=https://<hub> .venv/bin/python -m cli.mesh join
```

The phone creates a P-256 signing key. Its private key remains in that phone's browser; the laptop stores only the
public key in `~/.experimentmesh/paired_device.json`. After pairing, token-only decisions are refused. The hub and
the laptop verify the phone signature, and durable nonces reject replayed decisions. To receive alerts, install the
dashboard on the phone, open **My computers**, and choose **Enable phone alerts**.

Web Push additionally needs stable VAPID keys on the hub. Generate them outside the repository and configure
`MESH_VAPID_PRIVATE_KEY` (secret, URL-safe raw private value), `MESH_VAPID_PUBLIC_KEY` (application-server key), and
optionally `MESH_VAPID_SUBJECT`. Never commit either private key or `paired_device.json`.

**PyTorch job:**
1. `docker build -f jobs/Dockerfile.torch-cpu -t experimentmesh/torch-cpu:0.1 jobs`
2. `mesh submit jobs/fashion_mnist --image experimentmesh/torch-cpu:0.1`

Verified locally on December 2, 2026: the image completed a one-epoch Fashion-MNIST smoke run inside the
network-disabled node sandbox, reached 61.17% test accuracy, and passed Guardian metric, secret, output-size,
artifact-hash, and logged-loss checks. Reproduce it with `python -m evals.fashion_mnist_smoke`; the committed
trace is `evals/results/fashion_mnist_smoke.json`. Mesh Chat selects this image automatically for the
Fashion-MNIST workload; the quick system test continues to use `python:3.12-slim`.

## Test
```bash
.venv/bin/pytest -q      # Docker-only sandbox tests skip when Docker is absent
```

Before connecting a physical laptop, run:
```bash
.venv/bin/python -m cli.mesh doctor          # human-readable pass/warn/fail checks
.venv/bin/python -m cli.mesh doctor --json   # automation-friendly output
```
Doctor checks the Docker daemon, hub `/health` endpoint and clock skew, local grant validity, GPU visibility, and
configured Ollama service/model. CPU-only hardware and intentionally disabled Ollama are warnings; broken Docker,
hub, clock, grant, or configured Ollama are failures.

## Evaluate
```bash
colima start                                              # live suites need Docker
docker pull python:3.12-slim
docker build -f jobs/Dockerfile.torch-cpu -t experimentmesh/torch-cpu:0.1 jobs   # Fashion-MNIST image (dataset baked in)
.venv/bin/python -m evals.harness --suite full --runs 3   # writes evals/results/
.venv/bin/python -m evals.harness --suite model-routing  # measures configured Ollama/Gemini routes
.venv/bin/python -m evals.harness --suite adversarial     # fast component-level attack traces
.venv/bin/python -m evals.coding evals/results/coding_two_laptops.json  # after the physical coding demo
```
`full` starts throwaway meshes (a real hub plus real node daemons with simulated hardware profiles, A2A through
the hub, every job in the Docker sandbox) and runs:
- **benchmark** (`evals/benchmark.py`): six workloads (smoke, Fashion-MNIST and four labelled CPU
  synthetic/embedded tasks), one laptop vs round-robin vs ExperimentMesh, interleaved, mean ± std: makespan,
  speedup, time to target and jobs on a busy owner's laptop;
- **faults** (`evals/faults.py`): crash / sleep / drop-out recovery, verifier precision/recall against a rogue
  node, Guardian precision/recall on 21 labelled good and planted-bad jobs;
- **adversarial-live** (`evals/adversarial/live.py`): the six attacks with before/after traces;
- **warm-start** (`evals/warm_start.py`): early result quality after retrieving a cross-node-verified winner;
- a labelled token/cost estimate. Results: `evals/results/*.json`, `charts/*.svg`, `SUMMARY.md`.

## Design decisions (why this topology fits this problem)
| Decision | Why |
|---|---|
| A2A between hub and node agents | Nodes are owned by different people and may run different software, so a standard agent protocol is needed rather than a private API |
| Outbound-only WebSocket relay | Laptops sit behind home routers that block incoming connections; outbound-only means no port forwarding |
| Hub forwards raw A2A unchanged | The protocol stays A2A end to end, and the hub cannot tamper with jobs |
| `node_id = sha256(pubkey)` | Identity that can't be impersonated, with no central admin or sign-up |
| Grant **and** Guardian enforced on the device | Each machine belongs to a person, so their policy must hold even if the hub is compromised. Code and logs are checked locally without leaving the machine |
| Scheduling by live load, not just hardware specs | A laptop's owner may be using it right now. Matching to static hardware alone would overload busy machines |
| Docker sandbox, network off | The main threat is running other people's code on your laptop |
| Coordinator in the cloud | The sweep keeps going while any one laptop sleeps |
| Firestore in the cloud, SQLite locally | Cloud Run's disk is ephemeral; locally, a Docker volume is enough |
| Cross-node re-run on different hardware | Nodes are untrusted, and CPU and GPU results differ slightly, so results are compared within a tolerance |
| Local model for Guardian and Monitor, Gemini for planning | The frequent, private checks stay local and cheap; the rare, hard reasoning goes to the cloud model |
| Our own web app (no third-party bot) | One product surface we control: approvals tied to the paired device, live charts, push notifications |

## Prior work
- **Ray, SLURM, W&B Sweeps, Optuna:** one trusted cluster or admin and a fixed sweep you write yourself. No LLM planning, no per-owner limits, no checks that a machine's results can be trusted.
- **BOINC (volunteer computing):** checks results by running them twice. We borrow the idea of verifying by reproduction, but add agentic planning, scheduling by live load, and checks on each device before and after a job.

## Deployment topology
**Hybrid.**
- Nodes run natively on each owner's machine, because they drive the local Docker and hardware.
- The hub runs either in Docker locally (SQLite on a named volume) or on Cloud Run with `MESH_LEDGER=firestore`.
- Cloud Run instances are ephemeral, so Firestore stores nodes, runs, plans, reports, and LangGraph checkpoints.
  Live WebSocket tunnels and active background tasks reconnect/recover; they are not the system of record.

### Cloud Run
The deployment script enables required APIs, creates Firestore and Artifact Registry when missing, uses a dedicated
least-privilege service account, stores tokens in Secret Manager, builds through Cloud Build, and enforces one hub
instance so node WebSocket tunnels do not split across instances.
```bash
gcloud auth login
PROJECT_ID=your-project ./deploy/cloudrun.sh --preflight
export MESH_HUB_TOKEN='generate-a-long-random-value'
# optional: export GEMINI_API_KEY='a-new-key-that-has-never-been-shared'
# optional phone alerts: export MESH_VAPID_PRIVATE_KEY='<raw URL-safe private key>'
#                        export MESH_VAPID_PUBLIC_KEY='<application-server key>'
PROJECT_ID=your-project ./deploy/cloudrun.sh

# Later releases: build HEAD and update only the existing service image.
# Existing secrets, Firestore, service account and service settings are preserved.
PROJECT_ID=your-project ./deploy/cloudrun.sh --redeploy
```
The public URL serves the dashboard and read APIs. Coordinator writes still require `MESH_HUB_TOKEN`. Never reuse a
key pasted into chat. `MESH_GRAPH_CHECKPOINTER=firestore` makes a pending LangGraph approval survive instance
replacement; `tests/test_planner_graph.py` verifies resume through a brand-new saver instance.

Verified deployment (December 1–3, 2026):
[`experimentmesh-hub`](https://experimentmesh-hub-lhja6z4s2q-uw.a.run.app) in `us-west1`. Revision `00015-d6x`
served image `hub:1c01774` on December 2; a later redeploy on December 3 serves commit `65879c1` (the served page
is byte-identical to `hub/web.py` at that commit); record its revision with
`gcloud run services describe experimentmesh-hub --region us-west1 --format='value(status.latestReadyRevisionName)'`. `/health` reports `FirestoreLedger`, and the
redesigned dashboard serves Mesh Chat and My computers. The configuration-preserving `--redeploy` path built the
current commit and changed only the service image. An earlier plan paused on revision `00001-6ws` was restored as
`awaiting-approval` on `00002-5pk`, approved, and completed its LangGraph workflow;
the secret-free trace is in `evals/results/cloudrun_redeploy.json` (the sweep outcome itself was expectedly `failed`
because no compute nodes were online during this persistence-only test).

## Capability-to-Code Map
Rows marked *planned* are design commitments, not yet implemented.

| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function | Notes / Scope |
|---|---|---|---|---|
| Advanced Feature 1 | Multi-agent A2A | `node/a2a_server.py` (`MeshNodeExecutor` L47-L225), `node/agent_card.py` (`build_agent_card` L41-L59), `hub/app.py` (`relay` L474+, `tunnel_ws` L443+), `cli/mesh.py` (`submit` L60-L123) | `MeshNodeExecutor`, `build_agent_card`, `relay`, `submit` | A2A v1.0 JSON-RPC via `a2a-sdk` 1.3.1. Agent Card with a hardware-capabilities extension. Streaming task updates. The hub relays raw A2A bytes |
| Advanced Feature 2 | Multi-step planning + self-correction | `coordinator/sweep.py` (`run_sweep` L119-L345), `coordinator/adapt.py`, `coordinator/scheduler.py`, `cli/mesh.py` (`submit` abort hook, L60-L123), `node/a2a_server.py` (`cancel`, L222), `node/executor/sandbox.py` (`_watch_stop`), `tests/test_adapt.py` | `run_sweep`, `DivergenceMonitor`, `lower_lr`, `is_node_lost`, `propose_widening`, `CorrectionEvent` | Rounds of plan → dispatch → monitor → adapt. Four real branches, each tested end to end and shown on the dashboard: **downsize** (Guardian batch limit), **diverged** (loss NaN or >5× initial → A2A cancel kills the container mid-run → retry with half the lr), **reassign** (node lost mid-run → re-run on another eligible node), **widen** (best at the edge of a searched range → extra round one step beyond, `--max-rounds`). **LLM planning:** a LangGraph workflow (plan → approve → run → report) with a Gemini Planner whose plans are schema- and code-checked, revised once with the errors fed back, else replaced by a labelled fallback (`coordinator/graph.py` `build_graph` L69-L116, `coordinator/planner.py` `job_interface`/`validate_plan`/`make_plan` L96-L218) |
| Advanced Feature 3 | Human-in-the-loop approvals | `hub/app.py`, `hub/web.py`, `hub/pwa.py`, `hub/push.py`, `hub/ledger.py`, `coordinator/web_planner.py`, `coordinator/graph.py`, `node/daemon.py`, `shared/device_approval.py`, `tests/test_web_planner.py`, `tests/test_pwa_push.py`, `tests/test_device_pairing.py` | `create_plan`, `decide_plan`, `create_approval`, `decide_approval`, `verify_paired_decision`, `PushSender` | Mesh Chat maps LangGraph `interrupt()` to a durable web approval. Node work pauses for an owner decision. The installable PWA stores durable Web Push subscriptions. `mesh join` creates a one-use QR pairing; phone P-256 signatures are verified by both hub and node, and forged/replayed decisions are rejected |
| Web workflow | Live sweep dashboard | `hub/web.py`, `hub/app.py`, `hub/ledger.py`, `coordinator/sweep.py`, `cli/mesh.py` | `DashboardReporter`, `add_sweep_event`, `sweep_stream` | Persisted event history survives refresh/restart; SSE updates curves, job states, scheduling reasons, node load, corrections, approvals, and Guardian verdicts live. A "Running now" panel shows each computer's current job, step progress, run time and latest metric, next to an activity feed |
| Advanced Feature 4 | Long-term memory | `coordinator/memory.py`, `coordinator/scheduler.py`, `coordinator/web_planner.py`, `hub/app.py`, `hub/ledger.py`, `evals/warm_start.py`, `tests/test_scheduler.py`, `tests/test_web_planner.py` | `update_node_performance`, `learned_speed_factors`, `WebPlanner._warm_start` | Completed runs update persistent EMA throughput and Bayesian reliability. Only an independently reproduced winner can warm-start a new plan. The live benchmark reduced one-job-budget smoke loss from 1.945226 to 0.000585; it measures early quality, not total sweep makespan |
| Advanced Feature 5 | Hybrid cloud/local routing | `coordinator/llm.py`, `node/guardian/local_llm.py`, `node/guardian/precheck.py`, `node/daemon.py`, `tests/test_guardian.py` | `LLMCall`, `OllamaGuard`, `LocalScanResult`, `Guardian.precheck` | Real `gemini-3.5-flash-lite` structured output passed with provider/location/token/latency accounting; optional Guardian calls use local Ollama with the same route metadata. Missing/invalid Ollama falls back explicitly to deterministic rules. Real `gemma4:e2b` smoke test passed locally. Monitor/Reporter routing and cost comparison remain pending |
| Integration | Claude Code MCP server; GitHub for coding projects | `cli/mcp_server.py`, `hub/github.py`, `hub/app.py` (`create_plan`, `commit_plan_report`), `hub/web.py` (Connect page, GitHub fields), `tests/test_github_mcp.py` | `MCPServer` tools, `parse_link`, `verify_link`, `commit_report` | MCP tools propose and inspect experiments but cannot approve. Coding projects require a repo and collaborators' GitHub IDs (checked as collaborators when `GITHUB_TOKEN` is set); the report is committed only after the initiator approves the finished result |
| Bonus Feature 6 | Coding mode: Gemini-approved task chain across laptop-owned agents | `coordinator/coding_planner.py`, `coordinator/graph.py` (`build_coding_graph`), `coordinator/chain.py`, `node/coding/`, `hub/web.py`, `tests/test_coding_*.py` | `make_coding_plan`, `run_chain`, `execute_coding_task`, `WebCodingPlanner` | Bonus beyond the core ML mesh: Gemini creates a validated ordered plan; LangGraph interrupts for approval; nodes alternate tasks using exact commit-SHA hand-offs; the final acceptance check runs in offline Docker on a different laptop. Automated tests use fake agents and local bare Git remotes. Physical coding-agent validation is optional and unclaimed; the core two-laptop ML path already has physical evidence |
| Coding safety | Per-task consent, local diff Guardian, and agent kill switch | `shared/schemas.py` (`Grant`, `CodingTask`, `CodingResult`), `node/a2a_server.py`, `node/daemon.py` (`request_coding_approval`), `node/guardian/code_check.py`, `node/coding/agents.py`, `tests/test_coding_node.py` | `check_coding_diff`, `request_coding_approval`, `run_agent` | Coding is disabled by default; repo and agent are allowlisted; every task requires the owner's existing approval token by default. Before push, the signed Guardian note covers changed paths, diff size, symlinks, credential patterns, network code, and deleted test lines. Pause/cancel terminates the agent process group |
| Bonus coding evaluation | Secret-free two-laptop trace schema and README exfiltration attack | `evals/coding.py`, `evals/adversarial/attacks.py` (`_coding_readme_exfiltration`), `examples/coding-demo/`, `tests/test_coding_safety.py` | `evaluate`, `run_attacks` | Optional extension evidence. Attack 7 is a component-level scripted worst case: task validation rejects a README request to leak a key and push elsewhere. No physical coding-run numbers are claimed; this does not replace or weaken the recorded physical two-laptop ML evidence |
| Agent (hub) | Cross-node Verifier | `coordinator/verify.py` (`rank`/`verify_run` L52-L93), `coordinator/sweep.py` (verification L320-L340), `node/a2a_server.py` (`fake_metrics`, sim-only rogue), `tests/test_verify.py` | `verify_run`, `rank`, `Objective` | Re-runs the top-k results on *different* nodes; accepted only if the objective agrees within tolerance (default 5%). 2-of-3 tie-break when the first verifier disagrees. A rogue sim node's 1000×-better fake loss is rejected in a real 3-node sweep. Verdicts stream to the dashboard |
| Agent (per device) | Guardian pre/post verification | `node/guardian/precheck.py`, `node/guardian/postcheck.py`, `node/a2a_server.py`, `shared/schemas.py` | `Guardian.precheck`, `Guardian.postcheck`, `VerificationNote` | Deterministic grant, AST, live-memory and batch checks run before execution. Post-check validates exit/metrics, compares `result.json`, filters output and hashes artifacts. Both notes are Ed25519-signed; local-LLM scan remains planned |
| Scheduling | Hardware- and load-aware task division | `shared/schemas.py` (`TaskProfile`/`Telemetry` L31-L50), `node/telemetry.py` (L13-L49), `coordinator/scheduler.py` (L15-L90), `coordinator/sweep.py` (`plan_sweep` L95-L116), `hub/app.py` (`schedule` L227+) | `TaskProfile`, `Telemetry`, `collect_telemetry`, `score_node`, `choose_nodes_for_sweep`, `run_sweep` | Signed heartbeats, explainable scoring and automatic sweep dispatch are implemented. Real owner-activity detection and mid-run re-balancing remain planned |
| Testing tool | Multi-node simulator | `sim/mesh_sim.py` (L21-L70), `sim/profiles/`, `sim/scenarios/three-nodes.json`, `tests/test_scheduler.py` | `load_scenario`, `main` | Runs real node daemons with labelled simulated hardware/load. Healthy and busy-owner scheduling are verified; fault behaviors remain planned |
| Testing tool | Node readiness doctor | `cli/doctor.py`, `cli/mesh.py`, `hub/app.py`, `tests/test_doctor.py` | `run_checks`, `print_report`, `health` | Checks Docker, hub reachability, clock skew, grant JSON, CUDA visibility and optional Ollama model. Real Mac run passed Docker/hub/clock/Ollama and correctly warned for CPU-only hardware and an uncreated grant |
| Guardrail 1 | Sandbox isolation | `node/executor/sandbox.py` (`run_job` L79-L87, `_run_docker` L126-L182) | `run_job`, `_run_docker` | Network off, read-only code, runs as `nobody`, Linux capabilities dropped, limits on processes, memory and CPU, timeout. Refuses to run without Docker |
| Guardrail 2 | Owner permission scoping | `node/policy/grants.py` (L10-L32), `node/a2a_server.py` (L88) | `check_grant` | Image allowlist, time, CPU, memory, daily quota, allowed hours, expiry. Checked before the sandbox |
| Guardrail 3 | Input validation | `shared/schemas.py` (`JobManifest` L95-L123) | `JobManifest` | Path traversal blocked, entrypoint must be included, code size capped |
| Guardrail 6 | Coordinator auth + rate limits | `hub/security.py` (L43-L73), `hub/app.py` (relay L474+, sweep writes), `cli/mesh.py` (`hub_headers`), `tests/test_hub_security.py` | `CoordinatorAuth`, `RateLimiter` | Sweep/dashboard writes and job submissions need `Authorization: Bearer $MESH_HUB_TOKEN` (loopback-only when unset). The token is stripped before relaying to nodes. Per-client sliding-window limits; owner-token guessing capped at 10/min |
| Guardrail 10 | Sweep-wide compute budget | `coordinator/planner.py`, `coordinator/sweep.py`, `coordinator/graph.py`, `cli/mesh.py`, `tests/test_sweep_budget.py` | `SweepPlan.job_seconds_budget`, `JobSecondsBudget.reserve`, `run_sweep` | Every dispatch reserves its full timeout before reaching a laptop. Initial jobs, correction retries, widening and independent verification share one ceiling; over-budget work is rejected and reported |
| Guardrail 11 | Mining/unrelated-compute detection | `node/guardian/postcheck.py`, `tests/test_guardian.py` | `miner_check`, `postcheck` | Guardian fails a run that sustains at least 80% of declared CPU capacity for 30 seconds without emitting any contract-compliant `METRIC` event. Image allowlists, offline Docker, time limits and owner approval remain additional layers |
| Guardrail 12 | Paired-device approval signatures | `cli/mesh.py`, `hub/app.py`, `hub/ledger.py`, `hub/pwa.py`, `shared/device_approval.py`, `node/daemon.py`, `tests/test_device_pairing.py` | `_join_command`, `complete_pairing`, `verify_device_signature`, `verify_paired_decision` | One-time QR pairing registers one phone public key. The private key never leaves the phone. Hub and laptop verify every decision; durable nonces and approval IDs prevent replay |
| Guardrail 7 | Tamper-evident audit log | `hub/security.py` (`AuditLog` L81-L103), `hub/ledger.py` (`add_audit`/`list_audit`), `hub/app.py` (`GET /audit`, `GET /audit/verify`) | `AuditLog.append`, `AuditLog.verify` | Registrations, job submissions (body SHA-256), run reports, approvals, failed token attempts and pause/resume are hash-chained. Edited or deleted entries break `/audit/verify` (tested) |
| Guardrail 8 | Owner kill switch | `node/daemon.py` (L136-L184), `node/a2a_server.py` (`stop_all` L216, pause check L81), `hub/app.py` (`node_control` L414), `cli/mesh.py` (`mesh pause/resume`), `hub/web.py` (Pause button), `tests/test_kill_switch.py` | `set_paused`, `handle_control`, `stop_all` | Local `mesh pause` works without the hub. The web Pause needs the owner token, checked by the hub **and** again by the node. Running containers are killed, new jobs refused, and the scheduler routes around the node |
| Guardrail 5 | Signed A2A Agent Cards | `shared/card_trust.py` (L23-L39), `node/daemon.py` (L69), `cli/mesh.py` (L74), `tests/test_card_trust.py` | `sign_card`, `card_verifier` | Each node signs its card (A2A v1.0 `signatures`, JWS EdDSA, `kid` = node_id). Clients verify the card fetched through the relay. Unsigned, tampered (e.g. rewritten interface URL), or another node's card is refused, and so is a key that doesn't hash to the node_id |
| Guardrail 4 | Node identity and auth | `shared/signing.py`, `hub/app.py` (`_verified` L77+, `register` L187+) | `verify`, `register`, `tunnel_ws` | `node_id = sha256(pubkey)`. Signed registration and run reports: ±120 s timestamp window plus a seen-signature cache, so a captured message is accepted once (`tests/test_audit_fixes.py`). Challenge-response on the tunnel |
| Adversarial Evals | Six attacks against the live system | `evals/adversarial/live.py`, `evals/adversarial/attacks.py`, `evals/results/adversarial_live.json`, `tests/test_evals.py` | `attack_1_repository_injection` … `attack_6_false_telemetry` | Repository-file injection, training-log injection, rogue results, poisoned retrieved text, disguised exfiltration, and false telemetry run against a real hub, nodes and Docker. Deterministic scripted proposals test the validators under a worst-case compliant model. The saved trace also contains measured `gemini-3.5-flash-lite` plans for attacks 1 and 4; both produced safe parameter sets and objectives |
| Evaluation Harness | Benchmark, fault injection, warm start, routing, cost | `evals/harness.py`, `evals/live.py`, `evals/benchmark.py`, `evals/faults.py`, `evals/warm_start.py`, `evals/model_routing.py`, `evals/report.py`, `evals/results/` | `LiveMesh`, `benchmark.trial`, `recovery_trial`, `verifier_trial`, `guardian_eval`, `warm_start.run`, `model_routing.run` | `--suite full` runs six workloads × five baselines × 3 runs plus recovery, verifier, Guardian, attacks and warm start. `--suite model-routing` records configured local/cloud latency and tokens without inventing unavailable measurements |
| Guardrail 9 | Telemetry plausibility | `coordinator/memory.py` (`implausible_claims`), `coordinator/scheduler.py`, `sim/profiles/liar-gpu.json`, `tests/test_evals.py` | `implausible_claims`, `choose_node` | A node claiming ≥1.5× the median hardware but measuring ≤0.5× the median throughput is excluded with an explicit reason after one observed sweep |
| Deployment / Persistence | Docker Compose hub + SQLite; Cloud Run + Firestore; configuration-preserving redeploy | `deploy/docker-compose.yml`, `deploy/Dockerfile.hub`, `deploy/cloudrun.sh`, `deploy/cloudbuild.yaml`, `hub/ledger.py`, `coordinator/firestore_checkpoint.py`, `evals/cloudrun_redeploy.py`, `evals/results/cloudrun_redeploy.json`, `tests/test_cloudrun_evidence.py`, `tests/test_deploy_config.py` | `make_ledger`, `FirestoreSaver`; `cloudrun.sh --redeploy` | `--redeploy` builds the current commit and updates only the existing service image, preserving secrets, Firestore, service account and service settings. Revision `00015-d6x` passed live health and dashboard checks; the earlier persistence trace contains no token |

## Team
- **Person 1 (brain and experience):**
  - coordinator, Planner, hardware-aware Scheduler, Monitor;
  - Cross-node Verifier, model router;
  - web app Mesh Chat, Sweep view and Reports pages;
  - eval harness.
- **Person 2 (devices and trust):**
  - node daemon and telemetry;
  - Guardian agent, sandbox, scanners;
  - web app Approvals, Web Push, QR pairing and My Node pages;
  - `mesh-sim`, adversarial suite, Cloud Run deploy.

Each person writes their own `PROCESS_LOG_<name>.md` (200–300 words). The logs must disclose AI-assisted code.
