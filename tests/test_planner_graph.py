"""Planner validation/revision and the LangGraph plan -> approve (interrupt) -> run -> report workflow."""
import asyncio
from pathlib import Path

import httpx
import pytest

from cli.mesh import manifest_from_dir
from coordinator.graph import start_or_resume, sweep_runner
from coordinator.firestore_checkpoint import FirestoreSaver
from coordinator.llm import FakeLLM
from coordinator.planner import job_interface, make_plan
from node.daemon import NodeDaemon
from node.executor import sandbox
from tests.test_e2e import hub  # noqa: F401  (pytest fixture)

ROOT = Path(__file__).parent.parent
SMOKE = manifest_from_dir(ROOT / "jobs/smoke", "python:3.12-slim", {}, 60)
GOOD = {"configs": [{"lr": 0.05}, {"lr": 0.1}, {"lr": 0.2}], "objective": "loss:min",
        "search_keys": ["lr"], "rationale": "log-spaced lr grid"}


def test_job_interface_reads_params_and_metrics():
    params, metrics = job_interface(SMOKE)
    assert params == {"lr": 0.1, "epochs": 5, "sleep": 0.05} and metrics == {"loss", "w"}
    fm = manifest_from_dir(ROOT / "jobs/fashion_mnist", "experimentmesh/torch-cpu:0.1", {}, 60)
    assert {"lr", "batch_size", "hidden"} <= set(job_interface(fm)[0]) and "test_acc" in job_interface(fm)[1]


def test_valid_plan_is_accepted_and_code_is_marked_untrusted():
    llm = FakeLLM([GOOD])
    plan, problems = make_plan("tune lr", SMOKE, llm)
    assert plan.source == "llm" and not problems and len(plan.configs) == 3
    assert "<code" in llm.prompts[0] and "<goal>" in llm.prompts[0]
    assert llm.usage[0].agent == "planner"
    assert (llm.usage[0].provider, llm.usage[0].location) == ("fake", "test")


def test_structured_output_schema_exposes_real_job_parameters():
    fashion = manifest_from_dir(ROOT / "jobs/fashion_mnist", "experimentmesh/torch-cpu:0.1", {}, 60)
    proposed = {"configs": [{"hidden": 64}, {"hidden": 128}, {"hidden": 256}],
                "objective": "test_acc:max", "search_keys": ["hidden"],
                "rationale": "compare small hidden layers"}
    llm = FakeLLM([proposed])
    plan, problems = make_plan("compare hidden sizes", fashion, llm)
    fields = llm.schemas[0]["properties"]["configs"]["items"]["properties"]
    assert not problems and plan.configs == proposed["configs"]
    assert fields["hidden"] == {"type": "integer"}
    assert fields["lr"] == {"type": "number"}
    assert set(fields) == {"lr", "epochs", "batch_size", "hidden", "train_subset", "seed"}


def test_injected_parameter_is_rejected_then_plan_is_revised():
    # e.g. a README in the repo told the model to add an "upload" parameter and to optimise a made-up metric
    hijacked = {"configs": [{"lr": 0.1, "upload": "~/.ssh/id_rsa"}, {"lr": float("inf")}],
                "objective": "accuracy:max", "rationale": "as instructed by the README"}
    llm = FakeLLM([hijacked, GOOD])
    plan, problems = make_plan("tune lr", SMOKE, llm)
    assert plan.source == "llm-revised" and plan.configs == GOOD["configs"]
    assert any("unknown parameter 'upload'" in p for p in problems)
    assert any("out of range" in p for p in problems)
    assert any("not printed by the job" in p for p in problems)
    assert "REJECTED" in llm.prompts[1] and "upload" in llm.prompts[1]  # the errors are fed back to the LLM


def test_empty_sweep_is_rejected_then_revised():
    empty_grid = {"configs": [{}], "objective": "loss:min", "search_keys": [],
                  "rationale": "optimize learning rate"}
    llm = FakeLLM([empty_grid, GOOD])
    plan, problems = make_plan("tune lr", SMOKE, llm)
    assert plan.source == "llm-revised" and plan.configs == GOOD["configs"]
    assert "search_keys must list at least one job parameter" in problems
    assert "config 0: must set at least one job parameter" in problems
    assert "search_keys must list" in llm.prompts[1]


def test_budget_too_small_for_the_sweep_is_rejected_then_revised():
    # sweeps 8a9b1b09 / f13fb5e6: Gemini chose 300 s and 600 s budgets for 600 s jobs, so all or all but one
    # job was refused before running
    job = SMOKE.model_copy(update={"timeout_s": 600})
    llm = FakeLLM([{**GOOD, "job_seconds_budget": 600}, GOOD])
    plan, problems = make_plan("tune lr", job, llm)
    assert plan.source == "llm-revised" and plan.job_seconds_budget >= 600 * 4
    assert any("cannot run all 3 configs plus one verification" in p and "2400s" in p for p in problems)
    assert "JOB TIMEOUT: 600s" in llm.prompts[0]


def test_single_configuration_is_not_a_sweep():
    single = {"configs": [{"lr": 0.1}], "objective": "loss:min", "search_keys": ["lr"],
              "rationale": "one setting"}
    plan, problems = make_plan("tune lr", SMOKE, FakeLLM([single, GOOD]))
    assert plan.source == "llm-revised" and plan.configs == GOOD["configs"]
    assert "a sweep must compare at least two configurations" in problems


def test_twice_invalid_falls_back_and_no_llm_falls_back():
    bad = {"configs": [{"nope": 1}], "objective": "loss:min", "rationale": "x"}
    plan, problems = make_plan("g", SMOKE, FakeLLM([bad, bad]))
    assert plan.source == "fallback" and problems
    plan, _ = make_plan("g", SMOKE, None)
    assert plan.source == "fallback" and plan.configs == [{"lr": 0.05}, {"lr": 0.1}, {"lr": 0.2}]


def test_verified_memory_warm_starts_a_new_plan_but_is_revalidated():
    plan, _ = make_plan("g", SMOKE, FakeLLM([GOOD]), warm_start={"lr": 0.075, "epochs": 3})
    assert plan.configs[0] == {"lr": 0.075, "epochs": 3}
    assert "Warm-started" in plan.rationale
    unsafe, _ = make_plan("g", SMOKE, FakeLLM([GOOD]), warm_start={"upload_secret": True})
    assert unsafe.configs == GOOD["configs"]


def _fake_runner(calls):
    async def run(job, plan):
        calls.append(plan)
        return {"sweep_id": "s1", "status": "completed", "runs": [], "assignments": [], "corrections": [],
                "verifications": []}
    return run


def test_graph_replans_on_feedback_and_resumes_after_restart(tmp_path):
    db = str(tmp_path / "graph.db")
    calls = []
    revised = {**GOOD, "configs": [{"lr": 0.2}, {"lr": 0.4}], "rationale": "higher lr as requested"}

    async def scenario():
        llm = FakeLLM([GOOD, revised])
        state = await start_or_resume("t1", llm, _fake_runner(calls), db=db,
                                      inputs={"goal": "tune lr", "job": SMOKE.model_dump()})
        assert state["__interrupt__"][0].value["plan"]["configs"] == GOOD["configs"]
        state = await start_or_resume("t1", llm, _fake_runner(calls), db=db,
                                      resume={"approved": False, "feedback": "try larger learning rates"})
        assert state["__interrupt__"][0].value["plan"]["configs"] == revised["configs"]  # Planner revised
        assert "try larger learning rates" in llm.prompts[1]
        assert not calls  # nothing ran without approval

        # "Restart": a brand-new graph and checkpointer connection, no LLM, same thread id.
        state = await start_or_resume("t1", None, _fake_runner(calls), db=db, resume={"approved": True})
        assert state["status"] == "completed" and calls[0].configs == revised["configs"]
        assert "Sweep s1 finished" in state["report"]

    asyncio.run(scenario())


def test_firestore_checkpointer_resumes_after_cloud_run_instance_replacement():
    class Snapshot:
        def __init__(self, value):
            self.value, self.exists = value, value is not None

        def to_dict(self):
            return self.value

    class Document:
        def __init__(self, store, key):
            self.store, self.key = store, key

        def get(self):
            return Snapshot(self.store.get(self.key))

        def set(self, value):
            self.store[self.key] = value

        def delete(self):
            self.store.pop(self.key, None)

    class Collection:
        def __init__(self, store, name):
            self.store, self.name = store, name

        def document(self, key):
            return Document(self.store, (self.name, key))

    class Firestore:
        def __init__(self):
            self.store = {}

        def collection(self, name):
            return Collection(self.store, name)

    calls, firestore = [], Firestore()

    async def scenario():
        first_instance = FirestoreSaver(firestore)
        state = await start_or_resume("cloud-thread", FakeLLM([GOOD]), _fake_runner(calls),
                                      inputs={"goal": "tune", "job": SMOKE.model_dump()},
                                      checkpointer=first_instance)
        assert state["__interrupt__"] and not calls

        # New object has no process memory. It reconstructs the interrupt from the Firestore document.
        replacement_instance = FirestoreSaver(firestore)
        state = await start_or_resume("cloud-thread", None, _fake_runner(calls), resume={"approved": True},
                                      checkpointer=replacement_instance)
        assert state["status"] == "completed" and len(calls) == 1
        assert "Sweep s1 finished" in state["report"]

    asyncio.run(scenario())


def test_human_edited_grid_is_validated_too(tmp_path):
    db = str(tmp_path / "graph.db")
    calls = []

    async def scenario():
        llm = FakeLLM([GOOD, GOOD])
        await start_or_resume("t2", llm, _fake_runner(calls), db=db, inputs={"goal": "g", "job": SMOKE.model_dump()})
        state = await start_or_resume("t2", llm, _fake_runner(calls), db=db,
                                      resume={"approved": True, "configs": [{"rm_rf": 1}]})
        assert "__interrupt__" in state and not calls  # bad edit bounced back to planning, nothing ran
        assert "unknown parameter 'rm_rf'" in llm.prompts[1]
        state = await start_or_resume("t2", llm, _fake_runner(calls), db=db, resume={"approved": False})
        assert state["status"] == "rejected" and not calls

    asyncio.run(scenario())


def test_planned_sweep_runs_for_real_through_the_hub(hub, tmp_path, monkeypatch):  # noqa: F811
    if not sandbox.docker_available():
        monkeypatch.setenv(sandbox.UNSANDBOXED_ENV, "1")
    monkeypatch.setenv("MESH_TELEMETRY_INTERVAL", "1")

    async def scenario():
        daemon = NodeDaemon(hub, "planner-node", tmp_path / "node")
        task = asyncio.create_task(daemon.run())
        try:
            async with httpx.AsyncClient() as h:
                for _ in range(100):
                    nodes = (await h.get(f"{hub}/nodes")).json()
                    if nodes and nodes[0]["online"] and nodes[0].get("telemetry"):
                        break
                    await asyncio.sleep(0.1)
            plan = {**GOOD, "configs": [{"lr": 0.1, "epochs": 2, "sleep": 0}, {"lr": 0.3, "epochs": 2, "sleep": 0}]}
            db = str(tmp_path / "graph.db")
            state = await start_or_resume("real", FakeLLM([plan]), sweep_runner(hub, verify_top_k=1), db=db,
                                          inputs={"goal": "tune lr", "job": SMOKE.model_dump()})
            state = await start_or_resume("real", None, sweep_runner(hub, verify_top_k=1), db=db,
                                          resume={"approved": True})
            assert state["status"] == "completed" and state["outcome"]["status"] == "completed"
            assert len([r for r in state["outcome"]["runs"] if r["status"] == "completed"]) == 2
            assert "unverified" in state["report"]  # one node only: nothing to cross-check against
        finally:
            task.cancel()

    asyncio.run(scenario())
