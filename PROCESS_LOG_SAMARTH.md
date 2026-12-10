# Process Log — Samarth Rajendra (samarthraj7)

**AI tools used.** Claude Code (Opus) in the Claude desktop app, for planning, code generation, running tests and checking the web app in a browser. Gemini is a runtime component (the Planner), not a coding aid.

**Development narrative.** I chose the project, wrote the proposal and diagrams, and built the first working system: the A2A node server, Docker sandbox, owner grants, hub relay, ledger and CLI. I then added signed Agent Cards, the cross-node verifier, self-correction (divergence abort, node-lost reassignment, range widening), hub hardening (access key, rate limits, audit log, kill switch, replay cache) and the LangGraph coordinator with Gemini planning and approval. I built the live evaluation harness (baselines, fault injection, six attacks), wrote the evaluation report, and recorded the two-laptop and LangSmith evidence. I added the Claude Code MCP server, GitHub linking and the web app's guided setup. For coding mode I wrote the plan and fixed the failures our live runs exposed.

**AI-generated code attribution.** Most code in my commits was written by Claude Code from my instructions; I set scope and acceptance criteria, reviewed diffs, and approved every push. No external code was copied.

**Verification narrative.** Every feature shipped with tests (164 pass) and a live check. Review and live runs caught real bugs: jobs could not see their files under colima, a NaN loss crashed the A2A stream, the Guardian rejected correct code in new folders, leftover files blocked the next coding task, and the sweep endpoints lacked authentication.

**What I learned.** Agents are easy to connect and hard to trust. Identity, consent, sandboxing and independent re-execution mattered more than prompting, and an LLM's output must be validated by code before it runs.
