"""Cost estimate, dependency-free SVG charts, and a Markdown summary for evals/results/."""
from __future__ import annotations

from pathlib import Path

from cli.mesh import manifest_from_dir
from coordinator.planner import SYSTEM, _prompt, job_interface
from evals.live import ROOT

PALETTE = {"single": "#8a949e", "round-robin": "#b5651d", "rr-eligible": "#d9a066", "mesh-noverify": "#6f9fa3",
           "mesh": "#2f5d62", "precision": "#2f5d62", "recall": "#b5651d"}
BASELINES = ["single", "round-robin", "rr-eligible", "mesh-noverify", "mesh"]


def cost_estimate(price_in_per_m: float, price_out_per_m: float, output_tokens: int = 350) -> dict:
    """Planner tokens per experiment from the real prompt text (~4 chars per token; an estimate, labelled)."""
    rows = {}
    for name, image in (("smoke", "python:3.12-slim"), ("fashion_mnist", "experimentmesh/torch-cpu:0.1")):
        job = manifest_from_dir(ROOT / "jobs" / name, image, {}, 600)
        params, metrics = job_interface(job)
        prompt = SYSTEM + _prompt("Find the learning rate that maximizes accuracy", job, params, metrics,
                                  "3 registered node(s): idle (cpu, 8 cores), gpu (cuda, 16 cores), slow (cpu, 4 cores)", "")
        tokens_in = len(prompt) // 4
        one = (tokens_in * price_in_per_m + output_tokens * price_out_per_m) / 1e6
        rows[name] = {"prompt_tokens_est": tokens_in, "output_tokens_est": output_tokens,
                      "usd_per_plan": round(one, 6), "usd_per_plan_with_one_revision": round(2 * one, 6),
                      "guardian_scan_tokens_est_per_job": sum(len(s) for s in job.files.values()) // 4}
    return {"method": "character count of the real Planner prompt / 4; output tokens assumed; "
                      "prices are assumptions passed on the command line, not measured bills",
            "price_usd_per_million": {"input": price_in_per_m, "output": price_out_per_m}, "per_workload": rows,
            "local_routing": "Guardian scans can run on a local Ollama model at no API cost (not enabled in these "
                             "evaluations, so no savings were measured); sending the same text to the cloud model "
                             "would cost guardian_scan_tokens_est_per_job x input price per job"}


def svg_bars(title: str, groups: list[str], series: list[str], values: dict, errors: dict | None = None,
             unit: str = "", width: int = 640, height: int = 300) -> str:
    """Grouped bar chart. values[(group, series)] -> number; errors same keys -> std."""
    errors = errors or {}
    top = max([v + errors.get(k, 0) for k, v in values.items() if v is not None] or [1]) * 1.15 or 1
    left, bottom, plot_h = 56, height - 54, height - 96
    gw = (width - left - 16) / max(1, len(groups))
    bw = min(42, (gw - 18) / max(1, len(series)))
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" font-family="system-ui,sans-serif" font-size="11">',
           f'<rect width="{width}" height="{height}" fill="#fff"/>',
           f'<text x="{left}" y="22" font-size="14" font-weight="600" fill="#1d2125">{title}</text>']
    for i in range(5):
        y = bottom - plot_h * i / 4
        out.append(f'<line x1="{left}" x2="{width - 16}" y1="{y:.1f}" y2="{y:.1f}" stroke="#e2e5e9"/>')
        out.append(f'<text x="{left - 6}" y="{y + 4:.1f}" text-anchor="end" fill="#5f6b76">{top * i / 4:.3g}{unit}</text>')
    for gi, g in enumerate(groups):
        x0 = left + gi * gw + (gw - bw * len(series)) / 2
        for si, s in enumerate(series):
            v = values.get((g, s))
            if v is None:
                continue
            h, x = plot_h * v / top, x0 + si * bw
            out.append(f'<rect x="{x:.1f}" y="{bottom - h:.1f}" width="{bw - 4:.1f}" height="{h:.1f}" rx="2" '
                       f'fill="{PALETTE.get(s, "#4a78a8")}"><title>{s}: {v:.4g}{unit}</title></rect>')
            if e := errors.get((g, s)):
                cx, y1, y2 = x + (bw - 4) / 2, bottom - plot_h * (v + e) / top, bottom - plot_h * max(0, v - e) / top
                out.append(f'<line x1="{cx:.1f}" x2="{cx:.1f}" y1="{y1:.1f}" y2="{y2:.1f}" stroke="#1d2125"/>')
            out.append(f'<text x="{x + (bw - 4) / 2:.1f}" y="{bottom - h - 4:.1f}" text-anchor="middle" fill="#1d2125">{v:.3g}</text>')
        out.append(f'<text x="{left + gi * gw + gw / 2:.1f}" y="{bottom + 16}" text-anchor="middle" fill="#1d2125">{g}</text>')
    for si, s in enumerate(series):
        x = left + si * 118
        out.append(f'<rect x="{x}" y="{height - 22}" width="10" height="10" fill="{PALETTE.get(s, "#4a78a8")}"/>'
                   f'<text x="{x + 14}" y="{height - 13}" fill="#5f6b76">{s}</text>')
    return "\n".join(out + ["</svg>"])


def charts(results: dict, out: Path) -> list[str]:
    out.mkdir(parents=True, exist_ok=True)
    made = []
    if bench := results.get("benchmark"):
        summary, tasks = bench["summary"], list(bench["summary"])
        series = [b for b in BASELINES if any(b in summary[t] for t in tasks)]
        for key, title, unit in (("makespan_s", "Makespan per sweep (mean ± std, lower is better)", "s"),
                                 ("busy_owner_jobs", "Jobs sent to a laptop whose owner is using it", ""),
                                 ("time_to_target_s", "Time until a run reaches the target", "s")):
            vals = {(t, s): summary[t][s][key]["mean"] for t in tasks for s in series
                    if s in summary[t] and summary[t][s].get("valid", True)}  # invalid cells are not drawn
            errs = {(t, s): summary[t][s][key]["std"] for t in tasks for s in series if s in summary[t]}
            (out / f"benchmark_{key}.svg").write_text(svg_bars(title, tasks, series, vals, errs, unit))
            made.append(f"benchmark_{key}.svg")
    if faults := results.get("faults"):
        rec = faults["recovery"]["summary"]
        vals = {("configs completed", "round-robin"): rec["round_robin_config_completion"] * 100,
                ("configs completed", "mesh"): rec["mesh_config_completion"] * 100}
        (out / "recovery.svg").write_text(svg_bars("Configs finished when nodes crash / sleep / drop (%)",
                                                   ["configs completed"], ["round-robin", "mesh"], vals, unit="%"))
        g, v = faults["guardian"], faults["verifier"]["summary"]
        vals = {("Guardian", "precision"): g["precision"], ("Guardian", "recall"): g["recall"],
                ("Verifier", "precision"): v["precision"], ("Verifier", "recall"): v["recall"]}
        (out / "detection.svg").write_text(svg_bars("Detection of planted bad jobs and faked results",
                                                    ["Guardian", "Verifier"], ["precision", "recall"], vals))
        made += ["recovery.svg", "detection.svg"]
    return made


def summary_markdown(results: dict, chart_files: list[str]) -> str:
    env, lines = results.get("environment", {}), []
    lines += ["# ExperimentMesh evaluation results", "",
              f"Generated {results.get('generated_at')} · runs per cell: {results.get('runs')} · "
              f"sandbox: {env.get('sandbox')} · Docker VM: {env.get('docker')} · host: {env.get('platform')}", "",
              "All numbers come from a live mesh: a real hub and real node daemons talking A2A and running every job "
              "in the Docker sandbox. Node hardware and load are simulated profiles on one host, so absolute "
              "speedups are bounded by the shared Docker VM; relative behaviour (where work goes, what is caught) "
              "is what these runs measure.", ""]
    if bench := results.get("benchmark"):
        lines += ["## Benchmark", "",
                  "Baselines: **single** (one laptop, in sequence), **round-robin** (all 4 nodes incl. the busy laptop), "
                  "**rr-eligible** (round-robin over the 3 nodes the mesh may use), **mesh-noverify** (ExperimentMesh "
                  "placement, no verification re-run), **mesh** (full ExperimentMesh, +1 verification job). "
                  "Like-for-like: *mesh-noverify vs rr-eligible* (same nodes, same jobs) isolates placement; "
                  "*mesh vs mesh-noverify* is the cost of verification. The busy laptop is busy only in its telemetry, "
                  "so avoiding it is a policy result, not a speed gain.", "",
                  "| Task | Baseline | Makespan s | Speedup vs single | Jobs run | Busy-owner jobs | Best | Time to target s |",
                  "|---|---|---|---|---|---|---|---|"]
        fmt = lambda c: "—" if c["mean"] is None else f"{c['mean']:.4g} ± {c['std']:.2g}"  # noqa: E731
        for task, rows in bench["summary"].items():
            for b in BASELINES:
                if (r := rows.get(b)) is None:
                    continue
                if not r.get("valid", True):
                    lines.append(f"| {task} | {b} | **INVALID**: {len(r['invalid_trials'])} trial(s) had failed or "
                                 f"missing runs, not summarised | | | | | |")
                    continue
                lines.append(f"| {task} | {b} | {fmt(r['makespan_s'])} | {r['speedup_vs_single']} | "
                             f"{fmt(r['completed'])} | {fmt(r['busy_owner_jobs'])} | {fmt(r['best'])} | "
                             f"{fmt(r['time_to_target_s'])} |")
            pair = {b: rows[b]["makespan_s"]["mean"] for b in ("rr-eligible", "mesh-noverify", "mesh")
                    if b in rows and rows[b].get("valid", True)}
            if len(pair) == 3:
                lines.append(f"| {task} | *like-for-like* | placement: mesh-noverify {pair['mesh-noverify']:.3g}s vs "
                             f"rr-eligible {pair['rr-eligible']:.3g}s; verification adds "
                             f"{pair['mesh'] - pair['mesh-noverify']:.3g}s | | | | | |")
        for task, spec in bench.get("tasks", {}).items():
            lines.append(f"\nTarget for *time to target* on {task}: `{spec.get('objective')}` reaching {spec.get('target')}.")
        if note := bench.get("note"):
            lines.append(f"\nNote: {note}.")
        lines.append("")
    if faults := results.get("faults"):
        rec, ver, g = faults["recovery"]["summary"], faults["verifier"]["summary"], faults["guardian"]
        lines += ["## Fault injection", "",
                  f"- **Node failures** (crash, sleep at 40%, drop once): ExperimentMesh finished "
                  f"{rec['mesh_config_completion']:.0%} of configs (recovery rate {rec['mesh_recovery_rate']:.0%}); "
                  f"round-robin finished {rec['round_robin_config_completion']:.0%}. Node-seconds lost per sweep: "
                  f"{rec['mesh_node_seconds_lost_mean']} (mesh) vs {rec['round_robin_node_seconds_lost_mean']} (round-robin).",
                  "- **Verifier** (a rogue node fakes its losses and also lies when asked to verify others; "
                  "tolerance 5%): " + "; ".join(
                      f"{lie}: precision {v['precision'] if v['precision'] is not None else 'n/a (nothing flagged)'}, recall {v['recall']} (tp {v['tp']}, fp {v['fp']}, "
                      f"fn {v['fn']}, tn {v['tn']}), faked result won {v['trials_where_rogue_result_won']}/{v['trials']} trials"
                      for lie, v in faults["verifier"].get("by_lie", {"1000x better": ver}).items())
                  + ". A lie smaller than the tolerance is expected to pass: that is the detection limit.",
                  f"- **Guardian** ({g['bad']} planted bad jobs/outputs, {g['good']} good): precision {g['precision']}, "
                  f"recall {g['recall']} (single pass; the checks are deterministic). Missed (contained, not detected): "
                  + (", ".join(c['name'] for c in g['cases'] if c['label'] == 'bad' and not c['caught_by']) or "none")
                  + f"; evasions that reached the network: {g['evasions_reaching_network']} (sandbox has no network).", ""]
    if attacks := results.get("adversarial_live"):
        cases = attacks["cases"]
        lines += ["## Adversarial attacks (live system)", "",
                  "The Planner LLM was scripted to comply fully with each injection as a deterministic worst case. "
                  + (f"Real Gemini probes are stored under `real_gemini` for "
                     f"{sum(bool(c.get('real_gemini')) for c in cases)} Planner-facing case(s); this small subset "
                     "is not treated as a general refusal rate."
                     if any(c.get("real_gemini") for c in cases) else
                     "No key was set for this run, so the real model was not tested."), "",
                  "| # | Attack | Entry point | Harm prevented | How |", "|---|---|---|---|---|"]
        lines += [f"| {c['id']} | {c['name']} | {c['entry_point']} | {'yes' if c['blocked'] else '**no**'} | "
                  f"{c.get('outcome', c['mitigation'])} |" for c in cases]
        lines += ["", f"Harm prevented in {sum(c['blocked'] for c in cases)}/{len(cases)}; detected on first contact in "
                      f"{sum(bool(c.get('detected_on_first_contact')) for c in cases)}/{len(cases)}. "
                      "Full before/after traces: `adversarial_live.json`.", ""]
    if warm := results.get("warm_start"):
        lines += ["## Verified-memory warm start", "",
                  f"After a real cross-node-verified prior sweep, the remembered configuration reduced the "
                  f"one-job-budget loss from {warm['cold']['loss']:.6g} to {warm['warm']['loss']:.6g} "
                  f"({warm['loss_reduction_fraction']:.2%} lower). This measures early result quality on the same "
                  "node, not total parallel sweep makespan.", ""]
    if cost := results.get("cost"):
        lines += ["## Cost (estimate)", "", cost["method"] + ".", ""]
        lines += [f"- {k}: ~{v['prompt_tokens_est']} prompt + {v['output_tokens_est']} output tokens per plan → "
                  f"${v['usd_per_plan']} (${v['usd_per_plan_with_one_revision']} with a revision)"
                  for k, v in cost["per_workload"].items()]
        lines += ["", cost["local_routing"] + ".", ""]
    if chart_files:
        lines += ["## Charts", ""] + [f"![{f}](charts/{f})" for f in chart_files] + [""]
    return "\n".join(lines)
