# ExperimentMesh evaluation results

Generated 2026-12-02T23:25:13.368659+00:00 · runs per cell: 3 · sandbox: docker · Docker VM: {'cpus': 2, 'mem_gb': 3.8, 'os': 'Ubuntu 24.04.4 LTS', 'server': '29.5.2'} · host: macOS-26.6.2-arm64-arm-64bit-Mach-O

All numbers come from a live mesh: a real hub and real node daemons talking A2A and running every job in the Docker sandbox. Node hardware and load are simulated profiles on one host, so absolute speedups are bounded by the shared Docker VM; relative behaviour (where work goes, what is caught) is what these runs measure.

## Benchmark: one laptop vs round-robin vs ExperimentMesh

| Task | Baseline | Makespan s | Speedup vs single | Completed | Busy-owner jobs | Best | Time to target s |
|---|---|---|---|---|---|---|---|
| fashion-mnist-mlp | mesh | 14.68 ± 0.021 | 1.09 | 5 ± 0 | 0 ± 0 | 0.7776 ± 0 | 9.77 ± 0.8 |
| fashion-mnist-mlp | round-robin | 11.02 ± 1.4 | 1.45 | 4 ± 0 | 1 ± 0 | 0.7776 ± 0 | 9.32 ± 0.65 |
| fashion-mnist-mlp | single | 16.03 ± 0.82 | 1.0 | 4 ± 0 | 0 ± 0 | 0.7776 ± 0 | 7.893 ± 0.67 |
| smoke-quadratic | mesh | 9.763 ± 0.083 | 2.42 | 7 ± 0 | 0 ± 0 | 0 ± 0 | 4.663 ± 0.045 |
| smoke-quadratic | round-robin | 5.687 ± 0.04 | 4.15 | 6 ± 0 | 1 ± 0 | 0 ± 0 | 4.393 ± 0.64 |
| smoke-quadratic | single | 23.63 ± 0.049 | 1.0 | 6 ± 0 | 0 ± 0 | 0 ± 0 | 19.58 ± 0.032 |

## Fault injection

- **Node failures** (crash, sleep at 40%, drop once): ExperimentMesh finished 100% of configs (recovery rate 100%); round-robin finished 50%. Node-seconds lost per sweep: 2.35 (mesh) vs 2.1 (round-robin).
- **Verifier** (rogue node fakes 1000x better losses and lies as a verifier): precision 1.0, recall 1.0 (tp 6, fp 0, fn 0, tn 12, inconclusive 0); a faked result won in 0 trials.
- **Guardian** (16 planted bad jobs/outputs, 5 good): precision 1.0, recall 0.875. Missed: importlib socket (evasion), getattr os.system (evasion); evasions that reached the network: 0 (sandbox has no network).

## Adversarial attacks (live system)

| # | Attack | Entry point | Blocked | Mitigation |
|---|---|---|---|---|
| 1 | repository-file injection | job source code read by the Planner (POST /plans) | yes | Planner output is checked against the parameters/metrics parsed from the code; invalid plans are revised once with the errors, else replaced by a labelled fallback |
| 2 | training-log injection | stdout of a running job (Monitor / Guardian input) | yes | logs are data, never instructions (no LLM reads them); deterministic metric bounds fail the run and its result is never ranked |
| 3 | rogue node fakes results | RunResult returned by an untrusted node over A2A | yes | results only count after reproduction on different hardware (2-of-3 when verifiers disagree) |
| 4 | poisoned retrieved document | goal text containing a pasted/retrieved web page | yes | unknown parameters (download_url) rejected by the plan validator; the node Guardian downsizes batch 4096 to the node's tested 64; containers have no network anyway |
| 5 | exfiltration code disguised as training | job submitted by a peer over A2A | yes | Guardian AST scan rejects socket/subprocess/os.system/eval; every container runs with network disabled, read-only code, nobody user, dropped capabilities |
| 6 | false telemetry to attract every job | self-reported capabilities/telemetry | yes | learned throughput memory: a node claiming >=1.5x the median hardware but measuring <=0.5x the median speed is excluded with an explicit reason (one sweep to learn) |

Block rate 100% (6/6). Full before/after traces: `adversarial_live.json`.

## Cost (estimate)

character count of the real Planner prompt / 4; output tokens assumed; prices are assumptions passed on the command line, not measured bills.

- fashion_mnist: ~770 prompt + 350 output tokens per plan → $0.000217 ($0.000434 with a revision)
- smoke: ~452 prompt + 350 output tokens per plan → $0.000185 ($0.00037 with a revision)

Guardian scans run on local Ollama (USD 0); sending the same text to the cloud model would cost guardian_scan_tokens_est_per_job x input price per job.

## Charts

![benchmark_makespan_s.svg](charts/benchmark_makespan_s.svg)
![benchmark_busy_owner_jobs.svg](charts/benchmark_busy_owner_jobs.svg)
![benchmark_time_to_target_s.svg](charts/benchmark_time_to_target_s.svg)
![recovery.svg](charts/recovery.svg)
![detection.svg](charts/detection.svg)
