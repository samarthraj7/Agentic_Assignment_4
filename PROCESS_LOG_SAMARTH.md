# Process Log — Samarth Rajendra (samarthraj7)

**AI tools used.** Claude Code (Opus) in the Claude desktop app, for brainstorming, planning, code generation, running tests and driving the browser to check the dashboard. Gemini is a runtime component (the Planner), not a coding aid.

**Development narrative.** I chose the project after rejecting two rounds of ideas: I wanted agents that split real work across teammates' machines and verify each other. I wrote the proposal, diagrams and full-grade checklist, then built the trust and protocol layer: the node A2A server, Docker sandbox, owner grants, hub relay and ledger, and CLI. I then added Ed25519-signed Agent Cards, the cross-node verifier (2-of-3 agreement, so a rogue node's faked result is rejected), the self-correction branches (divergence abort, node-lost reassignment, range widening), hub hardening (coordinator auth, rate limits, hash-chained audit log, owner kill switch), and the LangGraph coordinator with the Gemini Planner and human plan approval. Later I added a Claude Code MCP server, GitHub linking for coding projects, a redesigned dashboard, and the live evaluation harness with six attacks.

**AI-generated code attribution.** Most code in my commits was written by Claude Code from my instructions; I set scope, design decisions and acceptance criteria, reviewed diffs, and approved every push. No external code was copied.

**Verification narrative.** Every feature shipped with tests (163 pass now) and a live check on the dashboard using the simulator. Review caught real bugs: colima only mounts the home folder, so sandboxed jobs could not see their files; widening also widened `epochs`; a CLI error path exited the coordinator; and the sweep endpoints had no authentication.

**What I learned.** Agents are easy to connect and hard to trust. Identity, consent, sandboxing and independent re-execution mattered more than prompting, and an LLM's output must be validated by code before it runs.
