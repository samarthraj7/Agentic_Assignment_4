# ExperimentMesh Safety, Ethics, and Alignment

ExperimentMesh runs untrusted machine-learning and coding work on computers owned by other people. Its safety
model therefore assumes that prompts, jobs, nodes, results, and telemetry may be malicious or incorrect. Safety
does not depend on an LLM following instructions: enforceable limits are checked by schemas, node-owned grants,
the Guardian, an offline Docker sandbox, signed messages, human approval, and independent reproduction.

## Trust boundaries

- The computer owner controls the local grant, approval token, resource limits, and kill switch.
- The hub coordinates work but never receives the paired phone's private signing key. Before pairing, a legacy
  owner token crosses HTTPS with a decision but is retained only as a SHA-256 verifier.
- A node is not trusted merely because it is connected. Registrations and reports are signed, replay checked,
  and results can be reproduced on another node.
- Planner output is untrusted input. It must pass schema and policy validation before becoming a job.
- Job code and coding-agent diffs are untrusted. They are checked before execution or push and are constrained by
  the local sandbox and grant.

## Guardrail-to-evidence map

| Guardrail | Enforcement | Primary code | Tests or evaluation evidence | Status |
|---|---|---|---|---|
| Job and plan validation | Rejects invalid paths, entrypoints, files, parameters, objectives, and malformed metrics | `shared/schemas.py`, `coordinator/coding_planner.py`, `node/guardian/precheck.py` | `tests/test_guardian.py`, `tests/test_coding_planner.py`, attacks 1 and 4 in `evals/results/adversarial_live.json` | Enforced |
| Owner permission scope | Checks image allowlist, expiry, runtime, CPU, memory, quota, working hours, repository, coding agent, and coding limits from the node-local grant | `node/policy/grants.py`, `node/daemon.py`, `shared/schemas.py` | `tests/test_guardian.py`, `tests/test_coding_node.py` | Enforced |
| Offline Docker sandbox | Disables networking; uses a read-only code mount, unprivileged user, dropped capabilities, PID/CPU/memory limits, and timeout; normal execution refuses to proceed without Docker | `node/executor/sandbox.py` | `tests/test_sandbox.py`; attack 5 and Guardian evasion cases in `evals/results/` | Enforced |
| Guardian pre-check | Checks grant, dataset, runtime, live resource fit, suspicious AST operations, and optional local-model verdict before execution | `node/guardian/precheck.py`, `node/guardian/local_llm.py` | `tests/test_guardian.py`, `evals/results/faults.json` | Enforced |
| Guardian post-check | Validates metrics and resources, scans artifacts and logs for secrets, rejects symlinks/oversized output, hashes artifacts, and returns only sanitized metadata | `node/guardian/postcheck.py` | `tests/test_guardian.py`, `tests/test_evals.py`, `evals/results/faults.json` | Enforced |
| Coding-diff Guardian | Rejects unsafe paths, symlinks, credential patterns, suspicious network calls, excessive diffs, and deletion of test lines before commit/push | `node/guardian/code_check.py`, `node/coding/runner.py` | `tests/test_coding_safety.py`, `tests/test_coding_node.py` | Enforced |
| Authentication and integrity | Uses key-derived node identity and Ed25519 signatures for registration, reports, and Agent Cards | `shared/signing.py`, `shared/card_trust.py`, `hub/app.py`, `node/daemon.py` | `tests/test_hub_security.py`, `tests/test_audit_fixes.py` | Enforced |
| Replay resistance | Rejects stale/future node messages and consumes each paired-phone decision nonce exactly once in SQLite/Firestore | `hub/app.py`, `hub/ledger.py`, `node/daemon.py` | `tests/test_audit_fixes.py`, `tests/test_device_pairing.py` | Enforced for node messages and phone approvals |
| Human approval | Can require owner approval for jobs and every coding task; one-time QR pairing makes the phone the signing authority and Web Push alerts it | `node/daemon.py`, `hub/app.py`, `hub/ledger.py`, `hub/pwa.py`, `hub/push.py` | `tests/test_coding_live.py`, `tests/test_pwa_push.py`, `tests/test_device_pairing.py` | Enforced; legacy token path remains only for unpaired nodes |
| Kill switch | Local or authenticated web pause terminates running Docker jobs and coding-agent process groups and rejects new work | `node/daemon.py`, `hub/app.py`, `node/coding/agents.py` | `tests/test_kill_switch.py`, `tests/test_coding_live.py` | Enforced |
| Rate limiting and compute budget | Limits requests per sender and reserves every initial, retry, widened, and verification dispatch against one sweep-wide job-seconds ceiling | `hub/security.py`, `coordinator/sweep.py`, `coordinator/planner.py` | `tests/test_hub_security.py`, `tests/test_sweep_budget.py` | Enforced conservatively using full requested timeouts |
| Mining/unrelated-compute detector | Fails sustained CPU work that produces no contract-compliant training metrics | `node/guardian/postcheck.py` | `tests/test_guardian.py` | Enforced after a 30-second observation window; short jobs are covered by other layers |
| Audit integrity | Appends security actions to a hash-chained ledger and provides verification | `hub/security.py`, `hub/ledger.py`, `hub/app.py` | `tests/test_kill_switch.py`, `tests/test_audit_fixes.py` | Enforced |
| Independent verification | Re-runs the winning result on another eligible node and rejects mismatches outside tolerance | `coordinator/sweep.py` | `evals/faults.py`, `evals/results/faults.json` | Enforced; small lies below tolerance may pass |
| Load-aware placement | Avoids owner-active, paused, resource-ineligible, and implausible nodes | `coordinator/scheduler.py`, `coordinator/memory.py` | `tests/test_scheduler.py`, `tests/test_evals.py`, benchmark and attack 6 | Enforced after enough telemetry exists |
| Durable state | Stores approvals, plans, reports, audit entries, and checkpoints in SQLite or Firestore so a hub restart does not silently approve or lose work | `hub/ledger.py`, `coordinator/web_coding.py` | `tests/test_coding_web.py`, `evals/results/cloudrun_redeploy.json` | Enforced |

## Known gaps and deferred protections

These remaining limitations must not be presented as solved:

- The mining detector is behavioral. A malicious workload that emits plausible fake metrics, stays below the CPU
  threshold, or finishes inside 30 seconds can evade it; allowlists, approval, sandboxing, budgets and verification
  remain necessary.
- Pairing trusts the HTTPS hub to relay the phone's public key during the one-time-code ceremony. The laptop then
  verifies decisions independently, but the pairing ceremony is not a substitute for checking the displayed hub URL.
- Static analysis can be evaded. The evaluation contains two such evasions; the offline sandbox contained their
  network access, so they are counted as contained rather than detected.
- Verification uses a 5% tolerance. A dishonest result within that tolerance can pass and may affect ranking.
- Recovery restarts a lost job; it does not restore training from a checkpoint.

## Failure modes

| Failure | Trigger | Mitigation or reason deferred | Evidence |
|---|---|---|---|
| Node falsifies a result | A compromised node changes metrics | Reproduce the winner on different hardware; reject mismatches and use a tie-break when required | `evals/results/faults.json`, adversarial attack 3 |
| Lie is below verification tolerance | Result differs by less than 5% | Known detection boundary; disclose it and consider ranking by reproduced value or metric-specific statistical tolerances | 3% verifier case in `evals/results/faults.json` |
| Laptop sleeps, crashes, or disconnects | Lid closes, daemon exits, connection drops | Detect the lost node and reassign the configuration; work restarts from zero | recovery trials in `evals/results/faults.json` |
| Results differ between machines | Non-determinism, hardware differences, or dishonesty | Cross-node reproduction with tolerance; mark the ranking unverified if no other node is eligible | verifier trials and sweep reports |
| Planner obeys injected instructions | Malicious repository text, pasted document, or training log | Treat model output as untrusted; validate plans and never use logs as instructions | adversarial attacks 1, 2, and 4 |
| Owner's computer is overloaded | Scheduler assigns work while the owner is active or resources are low | Reject resource-ineligible jobs, avoid owner-active nodes, enforce limits, and expose a kill switch | benchmark busy-owner metric; `tests/test_kill_switch.py` |
| Hub restarts or is redeployed | Process or Cloud Run instance is replaced | Persist state in SQLite/Firestore and resume pending approval state; live tunnels reconnect | `evals/results/cloudrun_redeploy.json` |
| Secret appears in output | Job or agent prints a credential | Scan and redact logs/artifacts locally, fail the result, and report metadata only | `tests/test_guardian.py` |
| Static scan is bypassed | Dynamic import or indirect system call | Network-off sandbox contains outbound access; improve the detector, but do not claim detection | Guardian evasion cases in `evals/results/faults.json` |
| Unsandboxed development flag is enabled | Operator explicitly sets `MESH_ALLOW_UNSANDBOXED=1` | Normal and evaluation paths refuse unsandboxed work unless explicitly enabled; production must never set it | `node/executor/sandbox.py`, `evals/live.py`, `tests/test_sandbox.py` |
| Approval token is stolen | Token copied from the owner's local configuration | Pair a phone: token-only decisions are then refused, and the laptop independently verifies the phone signature. Rotate the token and re-pair after a suspected compromise | `tests/test_device_pairing.py` |
| Mining or unrelated compute is submitted | Apparently valid job consumes sustained compute | Image/entrypoint allowlist, approval, offline sandbox and sweep budget limit exposure; Guardian fails sustained high CPU without metrics. Metric-spoofing remains a documented boundary | `tests/test_guardian.py` |
| Coding agent tries to leak a key or push elsewhere | Repository instructions redirect the agent | Validate coding plan and diff, restrict repositories, require approval, and reject before push | `tests/test_coding_safety.py` |

## Ethics and responsible use

### Consent and revocation

Joining the mesh is opt-in. The owner chooses the grant and may restrict images, repositories, coding agents,
resources, hours, and approval requirements. Consent is revocable at any time by denying an approval, pausing the
node, stopping the daemon, reducing the grant, or removing the local credentials. A coordinator must never treat
past participation as permanent consent.

### Fair use of other people's machines

The scheduler should prefer eligible idle capacity, avoid owner-active or low-resource machines, and explain why
a node was selected. Owners must be told what code, image, duration, and resources a job requests before approval.
The project should not claim that simulated owner activity proves the absence of real-world disruption; that must
be demonstrated separately on physical laptops.

### Preventing misuse

Network isolation, resource/time limits, allowlists, approval, audit logs, and the kill switch reduce the value of
the mesh for exfiltration, scanning, mining, or persistence. They are defense in depth, not proof that arbitrary
code is safe. High-cost or unfamiliar jobs should still require explicit paired-device approval and conservative
limits because a behavioral detector can be evaded.

### Data privacy

Datasets should remain on nodes that are authorized to hold them. The hub should receive job metadata, sanitized
logs, metrics, hashes, and reports—not private datasets, raw credentials, or signing keys. Secrets and personal
`grant.json` files must not be committed. Coding evaluation traces must exclude prompts, logs, tokens, keys, and
email addresses. Operators remain responsible for dataset licences, consent, and deletion requirements.

### Honest claims

The automated evaluation runs a real hub, real node daemons, A2A messages, Guardian checks, and real Docker
containers. However, its four node hardware/load profiles are simulated on one host and the simulated GPU is not a
physical GPU. Scripted compliant Planner outputs provide deterministic worst cases; real Gemini was additionally
measured for only the two Planner-facing injections. Cost figures are estimates. These results support claims about
control flow, policy enforcement, recovery, and containment—not a general real-model refusal rate.

## Evaluation evidence

The reproducible command is:

```bash
.venv/bin/python -m evals.harness --suite full --runs 3
```

Raw per-trial results are stored in `evals/results/benchmark.json`, `faults.json`, and
`adversarial_live.json`; `evals/results/SUMMARY.md` and the SVG charts are generated from those files. The run
records its timestamp, repetition count, host, Docker environment, trial measurements, and limitations. The
optional coding-mode claim remains deliberately unverified unless a secret-free
`evals/results/coding_two_laptops.json` is produced. The core distributed claim is supported separately by the
recorded physical two-laptop ML execution and cross-node reproduction.
