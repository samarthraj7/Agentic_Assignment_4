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
Every row is implemented; line numbers were regenerated from the code on 2026-12-10. Where a row names a limitation,
it is stated in the Notes.

| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function | Notes / Scope |
|---|---|---|---|---|
| Advanced Feature 1 | Multi-agent A2A | `node/a2a_server.py` (`MeshNodeExecutor` L50-L304), `node/agent_card.py` (`build_agent_card` L41-L64), `hub/app.py` (`tunnel_ws` L688-L716, `relay` L719-L758), `cli/mesh.py` (`submit` L64-L135, `submit_coding` L138-L187) | `MeshNodeExecutor`, `build_agent_card`, `relay`, `submit` | A2A v1.0 JSON-RPC via `a2a-sdk` 1.3.1; signed Agent Cards; streaming task updates; the hub relays raw A2A bytes. Any number of laptops can join: tested with up to five node daemons on one host and with two physical laptops |
| Advanced Feature 2 | Multi-step planning + self-correction | `coordinator/sweep.py` (`run_sweep` L136-L371, `CorrectionEvent` L42-L49), `coordinator/adapt.py` (`DivergenceMonitor` L17-L34, `propose_widening` L53-L79), `coordinator/planner.py` (`validate_plan` L125-L159, `make_plan` L200-L221), `coordinator/graph.py` (`build_graph` L71-L118), `node/executor/sandbox.py` (`_watch_stop` L90-L102) | `run_sweep`, `DivergenceMonitor`, `propose_widening`, `make_plan`, `build_graph` | Plan → approve → dispatch → monitor → adapt → verify → report. Self-correction branches, each tested end to end: downsize, diverged (A2A cancel, retry with half the learning rate), reassign (node lost), rebalance (load changed mid-run), widen (best at the edge of the range). Gemini plans are checked in code, revised once with the errors, else replaced by a labelled fallback |
| Advanced Feature 3 | Human-in-the-loop approvals | `coordinator/graph.py` (`build_graph` L71-L118, LangGraph `interrupt()`), `coordinator/web_planner.py` (`WebPlanner.decide` L130-L155), `hub/app.py` (`create_plan` L244-L272, `decide_plan` L275-L297, `stop_plan` L300-L327, `create_approval` L563-L582, `decide_approval` L596-L648, `_push_approval` L111-L122), `node/daemon.py` (`request_approval` L132-L167, `request_coding_approval` L169-L200), `hub/push.py` (`PushSender` L8-L26), `hub/web.py` (Plan card, Approvals page) | `interrupt`, `WebPlanner.decide`, `decide_approval`, `PushSender` | Plan approval in the web app (approve, or request changes with Gemini); owner approval per job or coding task, with reduced limits allowed; Web Push to a paired phone; a stopped run clears its approvals |
| Web workflow | Live dashboard | `hub/web.py`, `hub/app.py` (`add_sweep_event` L509-L523, `sweep_events` L526-L529, `sweep_stream` L532-L560), `coordinator/sweep.py` (`DashboardReporter` L79-L102) | `DashboardReporter`, `add_sweep_event`, `sweep_stream` | Welcome and laptop-connection guide, per-laptop work lanes, live coding-agent activity, Stop button, Commands page |
| Advanced Feature 4 | Long-term memory | `coordinator/memory.py` (`update_node_performance` L7-L32, `learned_speed_factors` L35-L44, `implausible_claims` L53-L75), `coordinator/web_planner.py` (`WebPlanner._warm_start` L65-L76), `hub/ledger.py` (`SqliteLedger` L15-L175, `FirestoreLedger` L178-L305), `coordinator/firestore_checkpoint.py` (`FirestoreSaver` L22-L114), `evals/warm_start.py` (`run` L25-L58), `evals/second_sweep.py` (`run` L59-L69) | `update_node_performance`, `WebPlanner._warm_start`, `FirestoreLedger`, `FirestoreSaver` | Runs, plans, approvals, node speed and reliability persist in SQLite or Firestore and survive restarts and Cloud Run redeploys. Only an independently reproduced winner can warm-start a new plan (99.97% lower loss at a one-job budget). A second sweep reached the target sooner but its makespan was not shorter (`evals/results/second_sweep.json`) |
| Advanced Feature 5 | Hybrid cloud/local routing | `coordinator/llm.py` (`LLMCall` L20-L27, `GeminiLLM` L37-L57), `node/guardian/local_llm.py` (`LocalScanResult` L26-L32, `OllamaGuard` L35-L70), `node/guardian/precheck.py` (`Guardian.precheck` L99-L168), `evals/model_routing.py` (`run` L15-L54) | `GeminiLLM`, `OllamaGuard`, `Guardian.precheck` | Routing by task: planning goes to the cloud model (Gemini); scanning job code goes to a local model (Ollama) on the owner's laptop, so code does not leave it, at no API cost. Every call records provider, location, tokens and latency. Measured locally (`gemma4:e2b`); the cloud side of the same comparison was not measured |
| Integration | Claude Code MCP server; GitHub for coding projects | `cli/mcp_server.py` (`create_plan` L80-L98), `hub/github.py` (`verify_link` L60-L82, `commit_report` L135-L156), `hub/app.py` (`commit_plan_report` L330-L349) | MCP tools, `verify_link`, `commit_report` | MCP tools propose and inspect experiments but cannot approve. Coding projects require a repository and collaborators' GitHub IDs |
| Bonus Feature 6 | Coding mode: Gemini-planned task chain across laptops' own coding agents | `coordinator/coding_planner.py` (`make_coding_plan` L79-L98), `coordinator/graph.py` (`build_coding_graph` L170-L210), `coordinator/chain.py` (`run_chain` L59-L71, `_run_chain` L74-L191), `node/coding/runner.py` (`execute_coding_task` L64-L169), `node/coding/agents.py` (`run_agent` L178-L240), `node/coding/workspace.py` (`WorkspaceManager.prepare` L49-L80), `coordinator/web_coding.py` (`WebCodingPlanner` L15-L110) | `make_coding_plan`, `run_chain`, `execute_coding_task`, `run_agent` | Claude Code and Codex on different laptops take turns, commit and push; the next laptop starts from the exact pushed commit; a different laptop re-runs the tests at the end. Live agent activity is streamed to the web app. Real runs: `evals/results/coding_runs.json` |
| Coding safety | Per-task consent, diff Guardian, agent kill switch | `node/guardian/code_check.py` (`check_coding_diff` L23-L83), `node/daemon.py` (`request_coding_approval` L169-L200), `node/coding/agents.py` (`run_agent` L178-L240), `shared/schemas.py` (`Grant`, `CodingTask`, `CodingResult`) | `check_coding_diff`, `request_coding_approval` | Owner opt-in and repository allowlist in the laptop's own grant; per-task approval; agents cannot push; the Guardian checks every diff before the node commits |
| Agent (hub) | Cross-node Verifier | `coordinator/verify.py` (`rank` L52-L56, `verify_run` L63-L93), `coordinator/sweep.py` (`run_sweep` L136-L371), `node/a2a_server.py` (`fake_metrics` L31-L39, simulator only) | `verify_run`, `rank` | Re-runs the best results on different nodes; 5% tolerance; 2-of-3 tie-break. Lies smaller than the tolerance pass (measured) |
| Agent (per device) | Guardian pre/post verification | `node/guardian/precheck.py` (`Guardian.precheck` L99-L168), `node/guardian/postcheck.py` (`postcheck` L133-L190, `PostcheckOutcome` L28-L31), `node/guardian/local_llm.py` (`OllamaGuard` L35-L70) | `Guardian.precheck`, `postcheck`, `VerificationNote` | Grant, static code scan, free memory, dataset, runtime and batch checks before running; exit status, metric bounds, result consistency, secret filter, sizes and hashes after. Optional local-model scan (Ollama), with a rules-only fallback. Both notes are Ed25519-signed |
| Scheduling | Hardware- and load-aware task division | `shared/schemas.py` (`TaskProfile` L31-L37, `Telemetry` L40-L51), `node/telemetry.py` (`collect_telemetry` L35-L49), `coordinator/scheduler.py` (`score_node` L15-L60, `choose_nodes_for_sweep` L75-L90), `coordinator/sweep.py` (`plan_sweep` L112-L133), `hub/app.py` (`schedule` L392-L397) | `score_node`, `choose_nodes_for_sweep`, `plan_sweep` | Signed heartbeats, explainable scoring, automatic dispatch and mid-run rebalancing. Owner activity is acted on when reported; real laptops currently report it as false (the simulator sets it) |
| Testing tool | Multi-node simulator with checks | `sim/mesh_sim.py` (`load_scenario` L22-L31, `main` L34-L76), `sim/check.py` (`run_check` L37-L82), `sim/profiles/`, `sim/scenarios/` | `load_scenario`, `run_check` | Real node daemons with simulated hardware and failures (slow, sleep at 40%, crash, offline-then-back, out-of-memory, rogue, liar). `--check` prints PASS/FAIL and metrics (`evals/results/resilience.json`) |
| Testing tool | Node readiness doctor | `cli/doctor.py` (`run_checks` L24-L85, `print_report` L88-L93), `hub/app.py` (`health` L224-L226) | `run_checks` | Docker, hub reachability, clock skew, grant, GPU and Ollama checks |
| Guardrail 1 | Sandbox isolation | `node/executor/sandbox.py` (`run_job` L79-L87, `_run_docker` L126-L182) | `run_job`, `_run_docker` | Network off, read-only code, unprivileged user, dropped capabilities, process/memory/CPU limits, timeout; refuses to run without Docker |
| Guardrail 2 | Owner permission scoping | `node/policy/grants.py` (`check_grant` L10-L32), `node/a2a_server.py` (`MeshNodeExecutor.execute` L71-L289) | `check_grant` | Image allowlist, time, CPU, memory, daily quota, hours, expiry; checked on the laptop before the sandbox |
| Guardrail 3 | Input validation | `shared/schemas.py` (`JobManifest` L230-L258), `coordinator/planner.py` (`validate_plan` L125-L159) | `JobManifest`, `validate_plan` | Path traversal blocked, entrypoint required, code size capped; plans limited to the job's real parameters and metrics |
| Guardrail 4 | Node identity and replay protection | `shared/signing.py` (`verify` L42-L48), `hub/app.py` (`_verified` L87-L101, `register` L352-L368, `report_run` L400-L415) | `verify`, `_verified`, `register` | `node_id = sha256(public key)`; signed registration and reports; ±120 s window plus a seen-signature cache; tunnel challenge-response |
| Guardrail 5 | Signed A2A Agent Cards | `shared/card_trust.py` (`sign_card` L23-L25, `card_verifier` L28-L39) | `sign_card`, `card_verifier` | Unsigned, tampered or substituted cards are refused |
| Guardrail 6 | Coordinator auth + rate limits | `hub/security.py` (`CoordinatorAuth` L43-L54, `RateLimiter` L57-L73), `cli/mesh.py` (`hub_headers` L34-L37), `hub/app.py` (`relay` L719-L758) | `CoordinatorAuth`, `RateLimiter` | Writes and job submissions need the hub access key; the key is never forwarded to laptops; per-client rate limits |
| Guardrail 7 | Tamper-evident audit log | `hub/security.py` (`AuditLog` L81-L103), `hub/ledger.py` (`FirestoreLedger.add_audit` L292-L293, `list_audit` L300-L305), `hub/app.py` (`audit_log` L651-L652, `audit_verify` L655-L656) | `AuditLog.append`, `AuditLog.verify` | Hash-chained; edits or deletions break `/audit/verify` |
| Guardrail 8 | Owner kill switch | `node/daemon.py` (`set_paused` L206-L213, `handle_control` L215-L239, `_pause_watch` L287-L297), `node/a2a_server.py` (`stop_all` L295-L299, `cancel` L301-L304), `hub/app.py` (`node_control` L659-L685) | `set_paused`, `handle_control`, `stop_all` | Local `mesh pause` works without the hub; web pause needs the owner token, checked by the hub and again by the laptop; kills running jobs and coding agents |
| Guardrail 9 | Telemetry plausibility | `coordinator/memory.py` (`implausible_claims` L53-L75), `coordinator/scheduler.py` (`score_node` L15-L60) | `implausible_claims` | Nodes whose claimed hardware contradicts their hub-measured speed are excluded; needs one sweep to learn |
| Guardrail 10 | Sweep-wide compute budget | `coordinator/sweep.py` (`JobSecondsBudget` L52-L66), `coordinator/planner.py` (`SweepPlan` L27-L35) | `JobSecondsBudget`, `SweepPlan.job_seconds_budget` | Stops dispatching when a sweep's job-seconds budget is used |
| Guardrail 11 | Mining / unrelated-compute detection | `node/guardian/postcheck.py` (`miner_check` L58-L69) | `miner_check` | Fails sustained high CPU with no training metrics |
| Guardrail 12 | Paired-device approval signatures | `cli/mesh.py` (`_join_command` L296-L333), `hub/app.py` (`create_pairing` L146-L161, `complete_pairing` L164-L184), `shared/device_approval.py` (`verify_device_signature` L23-L37, `validate_decision_payload` L40-L45) | `_join_command`, `verify_device_signature` | Once a phone is paired, token-only decisions are refused and the laptop checks the phone's signature |
| Adversarial Evals | Six attacks against the live system | `evals/adversarial/live.py` (`attack_1_repository_injection` L73-L102 … `attack_6_false_telemetry` L212-L238), `evals/results/adversarial_live.json` | `attack_1_…` to `attack_6_…` | Text, injection point, trace, mitigation and real Gemini's answer per attack; harm prevented 6/6, detected on first contact 4/6 |
| Evaluation Harness | Benchmark, faults, warm start, second sweep, routing, cost, resilience, coding runs | `evals/harness.py` (`main` L69-L99), `evals/live.py` (`LiveMesh` L50-L113), `evals/benchmark.py` (`trial` L107-L121), `evals/faults.py` (`recovery_trial` L38-L64, `verifier_trial` L76-L94, `guardian_eval` L170-L188), `evals/second_sweep.py` (`run` L59-L69), `evals/report.py` (`summary_markdown` L101-L189), `evals/results/` | `LiveMesh`, `trial`, `recovery_trial`, `verifier_trial`, `guardian_eval` | Real hub, nodes and Docker for every number; mean ± std over 3 runs; JSON, charts and `SUMMARY.md`; report in `docs/EVALUATION_REPORT.md` |
| Deployment / Persistence | Cloud Run + Firestore; Docker Compose + SQLite | `deploy/cloudrun.sh`, `deploy/cloudbuild.yaml`, `deploy/Dockerfile.hub`, `deploy/docker-compose.yml`, `hub/ledger.py` (`FirestoreLedger` L178-L305), `coordinator/firestore_checkpoint.py` (`FirestoreSaver` L22-L114) | `FirestoreLedger`, `FirestoreSaver`, `cloudrun.sh --redeploy` | State and pending approvals survive restarts and redeploys (`evals/results/cloudrun_redeploy.json`); `--redeploy` changes only the image and refuses uncommitted files; one hub instance |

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
