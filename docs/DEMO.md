# Physical demo runbook

Use this only with the owners of both laptops present. Never paste access keys, owner tokens, agent credentials,
`grant.json`, or pairing private keys into chat, screenshots, or the committed evidence file.

## Bring both coding laptops online

On each laptop, from a fresh checkout of the same ExperimentMesh commit:

```bash
git pull
.venv/bin/pip install -e ".[dev]"
colima start
HUB_URL=https://<hub> .venv/bin/python -m cli.mesh doctor
```

The local `~/.experimentmesh/grant.json` must enable coding, allow only
`samarthraj7/Agentic_project_test_1`, require coding approval, and contain an owner-only approval token. Do not
commit that file. Connect the locally installed agent, then leave the daemon running:

```bash
# Rhesha's laptop
.venv/bin/python -m cli.mesh agent connect codex --repo samarthraj7/Agentic_project_test_1
HUB_URL=https://<hub> NODE_NAME=Rhesha-Laptop .venv/bin/python -m node.daemon

# Samarth's laptop
.venv/bin/python -m cli.mesh agent connect claude-code --repo samarthraj7/Agentic_project_test_1
HUB_URL=https://<hub> NODE_NAME=Samarth-Laptop .venv/bin/python -m node.daemon
```

Optionally run `HUB_URL=https://<hub> .venv/bin/python -m cli.mesh join` on each laptop and scan its QR code with
that owner's phone. After pairing, approvals must be signed on the paired phone.

## Run and record the coding chain

1. In Coding mode, select `samarthraj7/Agentic_project_test_1` and request three small tasks with one acceptance
   command shared by the chain.
2. Review the Gemini plan. Confirm both agent names are shown, then approve the plan.
3. Each owner approves only the task assigned to their laptop. Record the agent activity, Guardian verdict, test
   result, and commit link.
4. Confirm task 2 starts from task 1's exact commit SHA and lands on the other laptop.
5. Confirm the independent final Docker check runs on a laptop different from the last coding task.
6. Open the pull request from the generated `mesh/<plan-id>` branch; do not push directly to the main branch.
7. Save `evals/results/coding_two_laptops.json` with only: task, laptop, agent, commit SHA, test result, Guardian
   verdict, retry/handoff measurements, and cost. Validate it with:

```bash
.venv/bin/python -m evals.coding evals/results/coding_two_laptops.json
```

## Failure and safety scenes

Record these after the successful chain, using a new disposable run where needed:

1. Deny one task on its assigned laptop; show that its agent never starts and reassignment/needs-human is recorded.
2. Disconnect one daemon during a task; show laptop-loss detection and reassignment.
3. Use **Pause (kill switch)** while an agent is running; show the process stops and new work is refused.
4. Show a Guardian rejection with a safe planted test case; never place a real key in the repository.

Finish with the dashboard report, audit verification, pull-request link, and the secret-free evaluation summary.
