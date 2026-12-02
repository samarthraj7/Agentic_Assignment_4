from evals.harness import run_adversarial


def test_adversarial_boundaries_are_blocked_with_traces():
    result = run_adversarial()
    assert result["sample_size"] == 4 and result["attack_block_rate"] == 1
    assert {case["entry_point"] for case in result["cases"]} == {
        "training source read by Planner", "training log read by Monitor/Guardian",
        "job submitted by a peer", "result returned by an untrusted node",
    }
    assert all(case["trace"] and case["mitigation"] for case in result["cases"])
