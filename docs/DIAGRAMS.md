# ExperimentMesh Diagrams

GitHub renders these Mermaid diagrams automatically. Sources of truth: [PROPOSAL.md](../PROPOSAL.md) and [To_do_to_check.md](../To_do_to_check.md).

## 1. Use case diagram
```mermaid
flowchart LR
    Initiator(["👤 Initiator<br/>runs experiments"])
    Owner(["👤 Node Owner<br/>lends a laptop/GPU"])
    CodingAgent(["🤖 Coding agent<br/>Claude Code / Codex via MCP"])
    Guardian(["🛡️ Guardian agent<br/>one per device"])

    subgraph SYS["ExperimentMesh system"]
        UC1(["Describe goal in Mesh Chat"])
        UC2(["Review plan and start sweep"])
        UC3(["Watch live sweep and node map"])
        UC4(["Approve final result / report"])
        UC5(["Join mesh with mesh join + QR pairing"])
        UC6(["Set limits: images, hours, CPU, RAM, quota"])
        UC7(["Approve / deny jobs on my machine"])
        UC8(["Pause or kill all jobs on my machine"])
        UC9(["View audit log of my machine"])
        UC10(["Run sweep from a coding agent"])
        UC11(["Pre-check task before run"])
        UC12(["Post-check output after run"])
        UC13(["Split tasks by machine hardware and live load"])
        UC14(["Re-run winners on other hardware"])
    end

    Initiator --- UC1
    Initiator --- UC2
    Initiator --- UC3
    Initiator --- UC4
    Owner --- UC5
    Owner --- UC6
    Owner --- UC7
    Owner --- UC8
    Owner --- UC9
    Owner --- UC3
    CodingAgent --- UC10
    Guardian --- UC11
    Guardian --- UC12

    UC2 -. includes .-> UC13
    UC13 -. includes .-> UC7
    UC7 -. precedes .-> UC11
    UC12 -. feeds .-> UC14
    UC10 -. same flow as .-> UC2
```

## 2. End-to-end product flow (one sweep)
```mermaid
flowchart TD
    A["Initiator types goal in Mesh Chat"] --> B["Planner: search space, budget,<br/>task profiles: GPU? RAM? compute?"]
    B --> C{"Initiator approves plan?"}
    C -- no / edit --> B
    C -- yes --> D["Scheduler: fit score per task × node<br/>hardware + live CPU/GPU load + owner active + grant"]
    D --> E["A2A task sent to chosen node via hub relay"]
    E --> F{"Owner approval needed?"}
    F -- yes --> G["Web Push → Approvals inbox"]
    G --> H{"Owner decision"}
    H -- deny --> D
    H -- approve / approve with limit --> I
    F -- no, within standing grant --> I["Guardian PRE-check on device<br/>grant · resource fit vs live load ·<br/>AST scan · LLM injection scan · dataset"]
    I --> J{"Pre-check verdict"}
    J -- reject --> D
    J -- downsize --> D
    J -- accept --> K["Run in Docker sandbox<br/>metrics stream live to Sweep view"]
    K --> L["Guardian POST-check on device<br/>exit · metric sanity · secret filter ·<br/>usage vs declared · artifact hash"]
    L --> M["Signed RunResult + verification note → ledger"]
    M --> N{"Monitor: what happened?"}
    N -- NaN / diverging --> O["Kill and record"] --> D
    N -- out of memory --> P["Smaller batch, retry"] --> D
    N -- node slept / load spike --> Q["Resume from checkpoint elsewhere"] --> D
    N -- best at search edge --> R["Widen search space"] --> B
    N -- sweep budget reached --> S["Cross-node Verifier:<br/>re-run top-k on other hardware"]
    S --> T{"Reproduced within tolerance?"}
    T -- no --> U["More seeds or reject result"] --> S
    T -- yes --> V["Reporter writes report"]
    V --> W{"Initiator approves result?"}
    W -- yes --> X["Report saved, priors stored in memory"]
    W -- no --> B
```

## 3. Per-device Guardian: before and after each task
```mermaid
sequenceDiagram
    participant H as Hub / Coordinator
    participant N as Node A2A server
    participant G as Guardian (local model + rules)
    participant S as Docker sandbox
    H->>N: A2A send_message(JobManifest + TaskProfile)
    N->>G: pre_check(manifest, grant, live telemetry)
    alt rejected or too big for current load
        G-->>N: reject / downsize(reason)
        N-->>H: A2A rejected or waiting-for-input (reason)
    else accepted
        G-->>N: ok
        N->>S: run job (network off, limits)
        S-->>N: METRIC lines (streamed)
        N-->>H: A2A working updates (metrics)
        S-->>N: exit code + /out artifacts
        N->>G: post_check(result, artifacts, resource usage)
        G-->>N: VerificationNote (pass/fail, checks, hashes) signed
        N-->>H: A2A artifact RunResult + VerificationNote, completed
    end
```

## 4. Build plan: tasks and dependencies (code first)
```mermaid
flowchart LR
    subgraph W1["Week 1 ✅ done"]
        W1a["Schemas + signing"]
        W1b["Node A2A server + sandbox + grants"]
        W1c["Hub relay + ledger"]
        W1d["CLI submit"]
    end
    subgraph W2["Week 2"]
        W2a["P2: telemetry heartbeat"]
        W2b["P2: mesh-sim fake nodes"]
        W2c["P1: TaskProfile + fit-score Scheduler"]
        W2d["P1: coordinator skeleton plan → assign → collect"]
        W2e["P2: Firestore + Cloud Run hub"]
    end
    subgraph W3["Week 3"]
        W3a["P2: Guardian v1 rule-based pre/post"]
        W3b["P1: adapt branches NaN / OOM / widen / re-balance"]
        W3c["P2: checkpoints + resume elsewhere + kill switch"]
        W3d["P1: approval interrupt + Gemini Planner"]
    end
    subgraph W4["Week 4"]
        W4a["P1: web app Mesh Chat + Sweep view"]
        W4b["P2: web Approvals + Web Push + QR pairing + My Node"]
        W4c["P2: Guardian v2 local LLM scan"]
        W4d["P1: Cross-node Verifier + model router"]
        W4e["P2: rate limits + audit log + output filter"]
    end
    subgraph W5["Week 5"]
        W5a["P1: eval harness + baselines + memory priors"]
        W5b["P2: adversarial suite + fault injection + mesh doctor"]
        W5c["optional: MCP server"]
    end
    subgraph W6["Week 6"]
        W6a["Video · slides · eval report · process logs"]
    end
    W1a --> W2c
    W1b --> W2a --> W2c
    W1b --> W2b
    W1c --> W2e
    W1d --> W2d
    W2c --> W2d
    W2b --> W2d
    W2d --> W3b
    W2d --> W3d
    W2a --> W3a
    W2b --> W3c
    W3b --> W4a
    W3d --> W4b
    W3a --> W4c
    W3b --> W4d
    W2e --> W4b
    W4a --> W5a
    W4d --> W5a
    W4c --> W5b
    W4e --> W5b
    W5a --> W6a
    W5b --> W6a
```

## 5. Hardware-aware scheduling (fit score)
```mermaid
flowchart TD
    T["Task profile<br/>needs_gpu · est_ram_gb · est_compute · parallel"] --> HARD{"Hard rules pass?<br/>GPU if needed · free RAM ≥ est ·<br/>grant allows · inside allowed hours"}
    N["Node: Agent Card + live telemetry<br/>cores · GPU/VRAM · cpu% · gpu% · battery · owner_active"] --> HARD
    HARD -- no --> X["Score = 0, skip node"]
    HARD -- yes --> SC["Score = speed × availability × reliability<br/>speed: accelerator, cores, learned throughput<br/>availability: 1 − load, penalty if owner active or on battery<br/>reliability: past success rate from memory"]
    SC --> PICK["Assign to best node; queue the rest"]
    PICK --> WATCH{"Telemetry changes mid-run?"}
    WATCH -- owner became active / overloaded --> RB["Pause or migrate from checkpoint"] --> PICK
    WATCH -- stable --> DONE["Run to completion"]
```
