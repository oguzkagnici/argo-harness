# Argo reference index

For a feature-by-feature overview, see [What Argo borrowed and why](RESEARCH_SUMMARY.md).

Start here to find the systems Argo has studied, what we learned and which evaluations we actually ran. The [decision log](DECISIONS.md) records the reasoning behind individual changes. [Status](STATUS.md) tracks what ships today. Older reviews describe the code at the time of the review.

[Harnesses](#harnesses) · [Terminals and orchestration](#terminals-and-orchestration) · [Related systems](#related-systems) · [Benchmark coverage](#benchmark-coverage) · [All benchmark scripts](#all-benchmark-scripts) · [Source review notes](#source-review-notes)

## Harnesses

**Source** means we inspected implementation files for a specific mechanism. **Docs** means public documentation, papers or product material. **Secondary** means third-party reporting. A comparison does not imply an integration, a license assessment or a head-to-head performance result.

| Harness | Review and evidence | Connection to Argo |
|---|---|---|
| [DeepSeek Harness (dsh)](https://github.com/deepseek-ai/deepseek-harness) | Source · [review §9](REFERENCE_REVIEW.md#9-source-level-cross-check-opencode-deepseek-harness-pi-hermes-openclaw-2026-12-08) | Whole-item vs text retention, exact omission counts and shrinking before an overflow retry. See [retention](../argo/tools/base.py) and [overflow tests](../tests/test_context_overflow.py). Separate from the DeepSeek model used in evaluations. |
| [DeepSeek Superagent prototype](https://github.com/deepseek-ai/dsh-superagent-prototype) | [Source review and local webhook probe](DSH_SUPERAGENT.md) · event identity, follow-up ownership, context-only subscriptions and resume checks. Proposed for replay. |
| [OpenCode](https://github.com/anomalyco/opencode) | Source · [review §9](REFERENCE_REVIEW.md#9-source-level-cross-check-opencode-deepseek-harness-pi-hermes-openclaw-2026-12-08) | Token attribution, reserve sizing and background summaries. Compare [Argo's context manager](../argo/core/context.py) before trying speculative summaries. |
| [Pi](https://github.com/badlogic/pi-mono) | Source · [review §9](REFERENCE_REVIEW.md#9-source-level-cross-check-opencode-deepseek-harness-pi-hermes-openclaw-2026-12-08) | Small skill descriptions and extension hooks. Compare [skill loading](../argo/tools/skills.py) and the cost of exposing tool schemas. |
| [Oh My Pi (omp)](https://github.com/can1357/oh-my-pi) | Source · [pruning, branching and edit anchors](#oh-my-pi) | Preferentially discard superseded reads, preserve failed-read evidence and detect stale edit anchors. Separate project from Pi. See the [Claude source review](SUBSCRIPTIONS.md#oh-my-pi-claude-source-review) and [provider sign-in and session affinity](SUBSCRIPTIONS.md#what-t3-code-and-oh-my-pi-contribute). |
| [Hermes Agent](https://github.com/NousResearch/hermes-agent) | Source · [review §9](REFERENCE_REVIEW.md#9-source-level-cross-check-opencode-deepseek-harness-pi-hermes-openclaw-2026-12-08) and [memory review](RESEARCH.md) | Bounded profile, working hypotheses and pre-compression memory checkpoint. Compare [dreaming](../argo/memory/dream.py) and [context handoff](../argo/core/context.py). |
| [Hermes One](https://hermesone.org/) | [Desktop review and seven UI libraries](gui/REFERENCES.md#hermes-one-and-desktop-density) · test project-scoped transcript search and memory inspection. |
| [OpenClaw](https://github.com/openclaw/openclaw) | Source · [review §9](REFERENCE_REVIEW.md#9-source-level-cross-check-opencode-deepseek-harness-pi-hermes-openclaw-2026-12-08) | Fractional reserve cap for small windows. Argo currently combines a fractional trigger with an absolute reserve. Test the boundary before changing it. |
| [OpenHands](https://github.com/OpenHands/OpenHands) | [Paper](https://arxiv.org/abs/2407.16741) and SDK source · [condensers](#openhands-and-codex) | Action and observation events, sandboxed work and composable context reduction. Compare [events](../argo/core/events.py) and [shell isolation](../argo/tools/shell.py). |
| [Codex CLI](https://github.com/openai/codex) | [Docs](https://developers.openai.com/codex) and source · [asynchronous compaction](#openhands-and-codex) | Workspace instructions, patch editing, permissions and speculative summary invalidation. See [architecture](ARCHITECTURE.md). |
| [NanoCode](https://github.com/nanocodexyz/nanocode) | Source · [pinned review](gui/REFERENCES.md#what-to-borrow-from-nanocode) | Cursor recovery, child coordination, replay-safe usage accounting and programmatic tool calls. Compare [live updates](../argo/server.py) and [usage](../argo/core/observability.py). |
| [Microsoft FreeHand](https://github.com/microsoft/FreeHand) | Source · [runtime comparison](HARNESS_RECOVERY.md) | Model-directed transcript editing and rollback. Test selective pruning without changing durable history. |
| [Vercel Labs fx](https://github.com/vercel-labs/fx) | Source · [ledger and linter review](HARNESS_RECOVERY.md) | Check summary claims against original events and flag failed calls described as successes. ACP is a Stage 8 candidate. The native CMCA result used the author's fxh fork. |

### Other coding agents and products

| Reference | Evidence | Relevant design |
|---|---|---|
| [Claude Code Projects](https://code.claude.com/docs/en/claude-projects) | [Projects and Captains comparison](PROJECTS.md#what-to-borrow) · public beta | Answer in place, reuse a worker or start a parallel thread. Keep project context separate from worker transcripts. |
| [Claude Code](https://code.claude.com/docs/en/overview) | Docs · [historical review and provenance](REFERENCE_REVIEW.md) | Proprietary harness. Plan mode, subagents, tool permissions, memory and compaction. Earlier third-party descriptions are unverified. |
| [Amp Code](https://ampcode.com/docs/customize/model-routing) | Docs · [routing plan](ROADMAP.md#multi-provider-orchestration-plan-2026-12-14) | Role-specific model choice and fallback. Compare [Argo connections](../argo/llm/client.py). |
| [Muse Code](https://dev.meta.ai/products/muse-code) and [ZCode](https://zcode.z.ai/en) | Product descriptions · [landscape](RESEARCH.md#2-codinggeneral-harness-landscape) | Parallel workers and reviewers, skills and browser delegation. No independent comparison of vendor performance. |
| [Agentless](https://arxiv.org/abs/2407.01489) | Paper · [Stage 7 rationale](DECISIONS.md) | Separate localization, generation and validation. Argo competition starts with operator-selected files. |

## Terminals and orchestration

[Workspace spacing audit](gui/REFERENCES.md#spacing-and-navigation-audit) ·
[Sloppenheimer post](https://x.com/sloppenheimer/status/2137316206050963861) ·
[Yasir Ahmad Noori dashboard video](https://x.com/yasirahmadnoori/status/2137165745285153208)

These tools operate at different layers. A terminal can keep a process reachable. A controller can track several agents. The harness still owns the model loop, tool policy and durable effects.

| Reference | Review and role | Argo connection or test |
|---|---|---|
| [OpenBot](https://openbot.run/) | [Source review and experiment queue](OPENBOT.md) · PolyForm Noncommercial | Explicit questions, queue reasons, history references and incremental routine updates. [Paired read probe](../benchmarks/README.md#history-read-probe). |
| [Pi Roam](https://pi.dev/roam) | [Server and collaboration review](PROJECTS.md#pi-roam-and-collaborative-sessions) | Local hosting, session workers, permission checks and explicit sharing. |
| [Capy](https://capy.ai/) | [Product documentation review](ROADMAP.md#capy-orchestration-experiments) · parallel agents | Group child completions, separate attention from thread state, approve swarm budgets and distinguish [subscription billing](SUBSCRIPTIONS.md#capy-and-claude-subscriptions) from compute. |
| [T3 Code](https://github.com/pingdotgg/t3code) | [Source review](SUBSCRIPTIONS.md#what-t3-code-and-oh-my-pi-contribute) · external agent control plane | Distinguish provider instances and sign-in methods. Keep child accounting separate and recheck worktree isolation before rollback. |
| [Moonship](https://bgnresearch.com/moonship/) | [Source review](MOONSHIP.md) | Desktop attention, durable processes and Claude Code CLI profiles. |
| [Letta swarm study](https://www.letta.com/blog/studying-swarm-architectures/) | [Comparison plan](MOONSHIP.md#worker-collaboration) | Isolate peer evidence sharing from model choice and worker count. |
| [Paseo](https://paseo.sh/) | [Source](https://github.com/getpaseo/paseo/blob/863401de4767b849767d1d8146b12f0a7b2548eb/packages/server/src/server/agent-attention-policy.ts) and [workspace design](gui/REFERENCES.md) · multi-machine agent supervision | Focus and recent activity inform notification delivery. Try two clients focused on different goals. Suppress duplicate alerts without hiding a pending decision. |
| [Turnstone](https://myturnstone.ai/facts) | Product docs · specialist identity, individual memory and shared Brain | [Argo specialists](../benchmarks/specialist_memory.py) have explicit sharing and scoped notes. Keep private recall canaries and stale-edit checks when adding a GUI for sharing. |
| [Herdr](https://herdr.dev/) and [Herdr Core](https://github.com/herdrdev/herdr-core) | Product docs and [reconnect tests](https://github.com/herdrdev/herdr-core/blob/74d904e41df36f1470cdd4cbf9c8442e0b76064d/crates/herdr-core/tests/reconnect.rs) · persistent terminals and agent handoff | Herdr drops a spawn acknowledgment in a proxy test. Compare [Argo's lost approval response](../tests/test_daemon.py). Test reattaching after a server restart before adding remote launch. |
| [Orca](https://orca.dev/) | Product docs and [mobile creation recovery](https://github.com/stablyai/orca/blob/e6940c3f96fbb89e07a1c88b792add2876fe432f/mobile/src/new-workspace/creation/replay-on-ambiguous-delivery.ts) · parallel agents in separate worktrees | Reuses request identity only with durable or time-bounded deduplication support. Argo [reads the receipt](../argo/ui/workspace.js) after ambiguous approval delivery. Do not replay arbitrary tools. |
| [Rex](https://www.superlogical.com/rex) | Product docs · cross-device terminal with SSH and Tailscale | Reference for moving between machines. A terminal connection alone cannot establish whether a goal or a tool completed. |
| [Google Antigravity](https://antigravity.google/) | [Design review](gui/REFERENCES.md) · manager and editor | Keep the task view focused and test a separate multi-agent overview. |
| [ChatGPT desktop](https://openai.com/chatgpt/desktop/), [Claude Cowork](https://claude.com/product/cowork), [Claude Code desktop](https://code.claude.com/docs/en/desktop) and [Apple materials](https://developer.apple.com/design/human-interface-guidelines/materials) | [Public UI references](gui/REFERENCES.md) | Floating composer, progress inspector, layered surfaces and reduced transparency. See the [live workspace](gui/README.md). |
| Claude Duet, OpenAI Dots, Grok Bot and Instinct | [Product comparison](RESEARCH.md#32-product-comparison) · first-party descriptions for Duet and Dots, secondary reports for Grok Bot and Instinct | Background triggers, confirmations, outbox pacing and inspectable memory. |

## Related systems

| Area | References and evidence | Where to look in Argo |
|---|---|---|
| Durable agents | [LangGraph](https://docs.langchain.com/oss/python/langgraph/durable-execution), [Temporal](https://docs.temporal.io/child-workflows), [AWS Step Functions](https://docs.aws.amazon.com/step-functions/latest/apireference/API_GetExecutionHistory.html), [Azure Durable Functions](https://learn.microsoft.com/en-us/azure/azure-functions/durable/durable-functions-overview) | [Daemon](../argo/daemon.py) checkpoints, child results, event history and recovery. |
| Reliable delivery and preview | [SQLite isolation](https://www.sqlite.org/isolation.html), [AWS transactional outbox](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html), [Terraform plan](https://developer.hashicorp.com/terraform/cli/commands/plan), [Ansible check mode](https://docs.ansible.com/ansible/latest/playbook_guide/playbooks_checkmode.html) | [Outbox](../argo/core/outbox.py) and [workflow replay](../argo/workflows). |
| Web search | [Tavily](https://tavily.com/pricing) and [Exa](https://exa.ai/docs/reference/search) | [Provider choices and comparison plan](CONNECTIONS.md#web-search). Fixture checks only. |
| Subscriptions | [OpenAI plan usage](https://developers.openai.com/siwc/token-sharing-open-source), [Copilot SDK](https://github.com/github/copilot-sdk/blob/main/docs/auth/authenticate.md), [Claude SDK](https://code.claude.com/docs/en/agent-sdk/overview), [Z.ai](https://docs.z.ai/devpack/tool/others) | [Access matrix and validation gates](SUBSCRIPTIONS.md). OAuth, plan entitlement and API billing are independent decisions. |
| [ACP](https://agentclientprotocol.com/get-started/introduction) and [JetBrains](https://www.jetbrains.com/acp/) | [Client and agent roles](ACP.md) | Test Argo as a local IDE agent and retain the existing v1 client. |
| External runtime interfaces | [Claude print mode](https://code.claude.com/docs/en/headless), [Codex exec](https://developers.openai.com/codex/noninteractive/), [ACP v1](https://agentclientprotocol.com/protocol/v1/initialization) | [One-turn adapters](../argo/external.py) and [protocol tests](../tests/test_external.py). |
| Routing and protocols | [LiteLLM](https://docs.litellm.ai/docs/routing), [RouteLLM](https://arxiv.org/abs/2406.18665), [FrugalGPT](https://arxiv.org/abs/2305.05176), [MCP](https://modelcontextprotocol.io/), [OpenAI function calling](https://platform.openai.com/docs/guides/function-calling) | [Shared capacity](../argo/llm/capacity.py), [router](../argo/core/router.py), [MCP tools](../argo/tools/mcp.py) and wire adapters. Learned routing remains a comparison target. |
| Memory and reasoning | [Research bibliography](RESEARCH.md#12-sources) covers Anthropic Managed Agents, Dreams, Letta and UC Berkeley sleep-time compute, MemGPT, ReAct, CodeAct, Reflexion, Generative Agents and Lost in the Middle. | [Control loop](../argo/core/agent.py), [retrieval and consolidation](../argo/memory), [context](../argo/core/context.py). |
| Review and evidence | [Self-Refine](https://arxiv.org/abs/2303.17651), [W3C PROV](https://www.w3.org/TR/prov-overview/), BM25, reciprocal rank fusion and the [Qwen3 reranker](https://huggingface.co/Qwen/Qwen3-Reranker-8B) | [Report verification](DEEP_RESEARCH.md) and [decision log](DECISIONS.md). |

## Benchmark coverage

Use [evaluation standards](EVALS.md), the [benchmark log](../benchmarks/README.md), [current results](STATUS.md#evals) and [raw records](../benchmarks/results) together. A dataset subset, local imitation and official full-suite run answer different questions.

### External data used in Argo runs

| Benchmark | Scope and evidence |
|---|---|
| [HumanEval](https://github.com/openai/human-eval) | Provider completion and unit-test subset. See [protocol](../benchmarks/README.md#1-humaneval-code-generation). |
| [SWE-bench Lite](https://github.com/SWE-bench/SWE-bench) | [Official harness subset](../benchmarks/README.md#14-swe-bench-lite-subset-official-harness). Separate [Stage 7 pilot](../benchmarks/README.md#worktree-competition) uses targeted local fail-to-pass tests. The [reproducer replay](../benchmarks/README.md#public-reproducer-replay) reused archived predictions. |
| [BEIR](https://github.com/beir-cellar/beir) · SciFact and NFCorpus | [Retrieval experiments](../benchmarks/README.md#2-beir-scifact-retrieval) span sampled and full-corpus conditions. Coverage varies by ranker and query set. |
| [BFCL v4](https://gorilla.cs.berkeley.edu/leaderboard.html) | [Function calling pilots](../benchmarks/README.md#berkeley-function-calling-leaderboard-v4) include single, parallel and multi-turn traces and a role-routing replay. |
| [LongMemEval-S](https://github.com/xiaowu0162/LongMemEval) | [Evidence retrieval and answer pilots](../benchmarks/README.md#longmemeval-s). Full-split evidence recall and sampled answer accuracy are separate metrics. |

### Local adaptations and external research

| Benchmark or evaluation | What the repository supports |
|---|---|
| [AgentDojo](https://github.com/ethz-spylab/agentdojo) | Local direct and adaptive injection attacks, including multi-turn priming. The published suite remains open. |
| [WebArena](https://webarena.dev/), [OSWorld](https://os-world.github.io/) | Local stateful sites and Xvfb desktop tasks. See [computer use](COMPUTER_USE.md). Real deployments remain open. |
| [ALCE](https://arxiv.org/abs/2305.14627), [FEVER](https://arxiv.org/abs/1803.05355) | Local citation, multi-source evidence and correction checks. ASQA, QAMPARI and ELI5 are ALCE background datasets. |
| [GAIA](https://huggingface.co/datasets/gaia-benchmark/GAIA), [BrowseComp](https://openai.com/index/browsecomp/) | Local exact-answer tasks on cached pages. [Research evaluation plan](DEEP_RESEARCH.md) tracks public-suite follow-ups. |
| [DeepResearch Bench](DEEP_RESEARCH.md) | RACE and FACT inform report evaluation. Argo's fixed dossiers and claim review use local scoring. |
| [Chaos Monkey for Coding Agents (CMCA)](https://doi.org/10.5281/zenodo.25136683) | [Corrected release review](HARNESS_RECOVERY.md) and local failure tests. Argo has no published CMCA score. The daemon chaos suite is an independent benchmark. |
| [CL-Bench 1.0](https://continual-learning-bench.com/news/cl-bench-1-0/), [Harvey LAB](https://github.com/harveyai/harvey-labs), Stateful GSM-Symbolic and Stateful AIME | [Memory research](RESEARCH.md) and vendor or paper results only. Local dreaming experiments are separate. |
| DSBench, [Artificial Analysis Coding Agent Index](https://artificialanalysis.ai/agents/coding-agents/deepseek-harness), [SWE-Gym](https://arxiv.org/abs/2412.21139) | External harness and repair-selection references in [research](RESEARCH.md) and [Stage 7 decisions](DECISIONS.md#competing-repairs-and-a-read-only-workspace-2026-12-15). |
| τ-bench, MTEB, BRIGHT, AssistantBench and WebWalkerQA | Candidates for interactive tools, retrieval and web navigation in the [roadmap](ROADMAP.md). |
| FreshQA / FreshLLMs and Mind2Web | Freshness, false premises and realistic browser interaction in the [research survey](DEEP_RESEARCH.md#1-what-the-benchmarks-actually-measure). |

## All benchmark scripts

Each link opens the implementation. The scripts are grouped by the question they help answer. Some are analysis helpers or fixtures. Use the [benchmark log](../benchmarks/README.md) for run conditions and limitations.

| Area | Scripts |
|---|---|
| Code generation and repair | [HumanEval](../benchmarks/humaneval.py) · [SWE-bench Lite](../benchmarks/swebench_lite.py) · [Local repair](../benchmarks/repair.py) |
| Durable questions | [Protocol](../benchmarks/durable_questions_protocol.md) · [Restart and reply replay](../benchmarks/durable_questions.py) |
| Mission view | [Protocol](../benchmarks/mission_protocol.md) · [Navigation and status replay](../benchmarks/mission_view.py) |
| Evidence follow-ups | [Protocol](../benchmarks/evidence_protocol.md) · [Live clarification and worker checks](../benchmarks/evidence_pairs.py) · [Long identifier histories](../benchmarks/identifier_history.py) · [Long supervisor](../benchmarks/long_supervisor.py) |
| Interactive requests | [Protocol](../benchmarks/attention_protocol.md) · [Questions and waits](../benchmarks/attention.py) · [Live question use](../benchmarks/question_use.py) |
| Paired orchestration | [Protocol](../benchmarks/orchestration_protocol.md) · [Captain](../benchmarks/captain_pairs.py) · [Supervisor](../benchmarks/supervisor_pairs.py) · [Concurrent fallback](../benchmarks/fallback_bursts.py) |
| Continuity and reliability | [Protocol](../benchmarks/continuity_protocol.md) · [Live handoff and routing](../benchmarks/continuity_eval.py) · [Breaker replay](../benchmarks/breaker_replay.py) · [Sidebar navigation](../benchmarks/sidebar_navigation.py) |
| Supervisor handoff | [Same-session evidence lookup](../benchmarks/handoff_lookup.py) · [Paired message reads](../benchmarks/history_read_probe.py) |
| Captain scheduling | [Serial and parallel replay](../benchmarks/captain.py) |
| Stage 7 competition | [Paired proposals](../benchmarks/worktree_competition.py) · [Local grading](../benchmarks/grade_competition.py) · [Mutation control](../benchmarks/competition_replay.py) · [Public reproducer replay](../benchmarks/competition_witness.py) |
| Function calls and routing | [BFCL pilot](../benchmarks/bfcl_pilot.py) · [Multi-turn traces](../benchmarks/bfcl_multi_turn.py) · [Role replay](../benchmarks/role_replay.py) · [Reviewer choice](../benchmarks/reviewer_router.py) |
| Live paired routing | [Protocol](../benchmarks/live_routes_protocol.md) · [BFCL and patch review](../benchmarks/live_routes.py) |
| Reviewer context | [Protocol](../benchmarks/reviewer_context_protocol.md) · [Patch grading and execution feedback](../benchmarks/reviewer_context.py) |
| Long assignments | [Protocol](../benchmarks/long_review_protocol.md) · [Position-controlled review](../benchmarks/long_review.py) |
| Worktree transfer | [Delivery check](../benchmarks/review_transfer.py) · [Criteria](../benchmarks/long_review_protocol.md#worktree-transfer-check) |
| Live reviewer and mission visibility | [Protocol](../benchmarks/reviewer_mission_protocol.md) · [Review pairs](../benchmarks/criteria_review.py) · [Mission comparison](../benchmarks/mission_view.py) |
| Compaction evidence and desktop controls | [Protocol](../benchmarks/evidence_desktop_protocol.md) · [Summary checks](../benchmarks/summary_evidence.py) · [Keyboard and resize replay](../benchmarks/mission_view.py) |
| Read retention and desktop supervision | [Protocol](../benchmarks/pruning_desktop_protocol.md) · [Repeated reads](../benchmarks/repeated_reads.py) · [Live summaries](../benchmarks/live_summary.py) · [Quick switch and timeline](../benchmarks/mission_view.py) |
| Desktop transcript search and memory | [Protocol](../benchmarks/recall_protocol.md) · [Scoped replay](../benchmarks/desktop_recall.py) |
| Archive search and dependency paths | [Protocol](../benchmarks/archive_paths_protocol.md) · [FTS5 replay](../benchmarks/archive_search.py) · [Dependency replay](../benchmarks/dependency_paths.py) |
| Usage and memory controls | [Protocol](../benchmarks/usage_memory_protocol.md) · [Accounting and note replay](../benchmarks/usage_memory.py) |
| Scheduled occurrences and desktop controls | [Protocol](../benchmarks/schedule_protocol.md) · [Crash and restart replay](../benchmarks/schedule_replay.py) |
| Sidebar refresh and desktop progress | [Replay](../benchmarks/sidebar_replay.py) · [Desktop comparison](../tests/test_live_workspace.py) |
| Sidebar history cost | [Endpoint diagnostic](../benchmarks/sidebar_cost.py) · [Interpretation](MOONSHIP.md) |
| Worker health, inbox and incremental search | [Protocol](../benchmarks/monitor_protocol.md) · [Worker replay](../benchmarks/worker_monitor.py) · [Archive replay](../benchmarks/incremental_archive.py) |
| Strategy, calendar and archive churn | [Protocol](../benchmarks/strategy_protocol.md) · [Live strategies](../benchmarks/strategy.py) · [Calendar](../benchmarks/calendar_replay.py) · [Churn](../benchmarks/archive_churn.py) |
| Shared proposal and coding comparisons | [Protocol](../benchmarks/shared_review_protocol.md) · [Supervisor](../benchmarks/shared_review.py) · [Repairs](../benchmarks/paired_repair.py) · [Routing replay](../benchmarks/strategy_replay.py) |
| Scoped context and conditional repair | [Protocol](../benchmarks/click_protocol.md) · [Click regressions](../benchmarks/click_repair.py) · [Offline scoring](../benchmarks/click_score.py) |
| Automatic method context | [Protocol](../benchmarks/iter_context_protocol.md) · [more-itertools replay](../benchmarks/iter_context.py) |
| Diagnostic self-repair | [Protocol](../benchmarks/diagnostic_protocol.md) · [Paired retry and scoring](../benchmarks/diagnostic_repair.py) |
| Targeted edits and repeats | [Protocol](../benchmarks/targeted_protocol.md) · [Matched edits](../benchmarks/targeted_edit.py) · [Identical edits](../benchmarks/edit_guard.py) |
| Edit transfer and byte fidelity | [Protocol](../benchmarks/edit_transfer_protocol.md) · [Click model comparison](../benchmarks/edit_transfer.py) · [File replay](../benchmarks/edit_fidelity.py) |
| Conditional escalation and independent checks | [Protocol](../benchmarks/escalation_protocol.md) · [Live controls and replay](../benchmarks/escalation.py) |
| Generated regression tests | [Protocol](../benchmarks/generated_checks_protocol.md) · [Independent verifier](../benchmarks/generated_checks.py) · [Parent feedback results](../benchmarks/README.md#parent-feedback-for-generated-tests) |
| Issue-only localization | [Agentless](https://arxiv.org/abs/2407.01489) · [Protocol](../benchmarks/localization_protocol.md) · [Localization and repairs](../benchmarks/localization.py) |
| Cross-project code navigation | [Aider repository map](https://aider.chat/docs/repomap.html) · [Protocol](../benchmarks/navigation_protocol.md) · [Symbol and reference comparison](../benchmarks/navigation.py) |
| Separate location hints | [Protocol](../benchmarks/navigation_protocol.md#separate-location-hints) · [Matched location comparison](../benchmarks/location_hints.py) |
| Issue descriptions and reproduction excerpts | [Protocol](../benchmarks/issue_context_protocol.md) · [Runner](../benchmarks/issue_context.py) · [Pinned reports](../benchmarks/issue_context_cases.json) |
| Traceback locations | [Protocol](../benchmarks/traceback_protocol.md) · [Reports](../benchmarks/traceback_cases.json) · [Runner](../benchmarks/traceback_navigation.py) |
| Traceback-assisted repair | [Protocol](../benchmarks/trace_repair_protocol.md) · [Matched Argo worker runs](../benchmarks/trace_repair.py) |
| Remaining-step reminders | [Protocol](../benchmarks/step_budget_protocol.md) · [Replay and worker comparison](../benchmarks/step_budget.py) |
| Evidence preparation and memory synthesis | [Protocol](../benchmarks/current_protocol.md) · [Projection](../benchmarks/current_evidence.py) · [Blind selection and readers](../benchmarks/blind_memory.py) |
| Ranked selection and desktop worker map | [Protocol](../benchmarks/ranked_protocol.md) · [Selection](../benchmarks/ranked_selection.py) · [Desktop replay](../benchmarks/worker_map.py) |
| Early feedback and live scheduling | [Protocol](../benchmarks/checkpoint_protocol.md) · [One-bundle repair](../benchmarks/early_feedback.py) · [Live worker scheduling](../benchmarks/live_checkpoint.py) |
| Contract verification and peer evidence | [Protocol](../benchmarks/contract_protocol.md) · [Label probes](../benchmarks/contract_repair.py) · [Checkpoint replay](../benchmarks/peer_evidence.py) |
| Matched helper repairs | [Protocol](../benchmarks/paired_helpers_protocol.md) · [Two-file control and worker benchmark](../benchmarks/paired_helpers.py) |
| Delegated criteria | [Protocol](../benchmarks/continuity_ui_protocol.md) · [Compaction and handoff](../benchmarks/criteria_transfer.py) |
| Conversation layout | [Protocol](../benchmarks/continuity_ui_protocol.md) · [Chromium replay](../benchmarks/chat_layout.py) |
| Worktree verdicts | [Protocol](../benchmarks/review_verdict_protocol.md) · [Parser replay](../benchmarks/review_verdict.py) |
| Matched routing | [Protocol](../benchmarks/matched_routes_protocol.md) · [Two-provider quota replay](../benchmarks/matched_routes.py) |
| Managed routing | [Provider fault simulator](../benchmarks/provider_sim.py) · [Fixed versus task preference](../benchmarks/managed_routes.py) · [Measurements](../benchmarks/README.md#managed-routing-control) |
| Provider protocols and budgets | [Wire parity](../benchmarks/provider_parity.py) · [Concurrency](../benchmarks/provider_capacity.py) · [Limits and fallback](../benchmarks/provider_scheduling.py) |
| Context and question retention | [Policy matrix](../benchmarks/context_bench.py) · [Live token chain](../benchmarks/context_live.py) · [Question anchor](../benchmarks/question_anchor.py) |
| Whole items and omitted evidence | [Item retention](../benchmarks/tool_item_retention.py) · [Grounded answers](../benchmarks/tool_item_retention_answer.py) · [Targeted lookup](../benchmarks/tool_item_retention_lookup.py) · [Read fallback](../benchmarks/tool_item_retention_recovery.py) · [Query refinement](../benchmarks/tool_item_retention_refinement.py) |
| BEIR retrieval | [Download fixtures](../benchmarks/fetch_data.py) · [Retrieval ablations](../benchmarks/retrieval.py) |
| LongMemEval evidence and answers | [Pilot](../benchmarks/longmemeval_pilot.py) · [Evidence recall](../benchmarks/longmemeval_retrieval.py) · [Reranking](../benchmarks/longmemeval_rerank.py) · [Dated evidence](../benchmarks/longmemeval_grounding.py) · [Held-out answers](../benchmarks/memory_heldout_answer.py) |
| Dreaming, corrections and specialists | [Learning loop](../benchmarks/memory_loop.py) · [Dream cadence](../benchmarks/dream_cadence.py) · [Note index](../benchmarks/memory_note_index.py) · [Current value](../benchmarks/memory_current_answer.py) · [Delayed corrections](../benchmarks/memory_delayed_correction.py) · [Specialist isolation](../benchmarks/specialist_memory.py) |
| Attribution, research and files | [Citation verification](../benchmarks/citation.py) · [Multi-hop answers](../benchmarks/deep_research.py) · [Document QA](../benchmarks/document_qa.py) |
| Report synthesis, review and export | [Rubric](../benchmarks/report.py) · [Evidence packets](../benchmarks/report_evidence.py) · [Claim review](../benchmarks/report_review.py) · [Fresh-draft control](../benchmarks/report_review_control.py) · [Checked export](../benchmarks/report_export.py) |
| Correction retrieval and crowding | [Correction recall](../benchmarks/correction_retrieval.py) · [Identifier slot](../benchmarks/correction_identifier.py) · [Semantic retrieval](../benchmarks/correction_semantic.py) · [Similar records](../benchmarks/correction_crowding.py) |
| Correction reranking | [Correction queries](../benchmarks/correction_rerank.py) · [Passage budget](../benchmarks/correction_rerank_budget.py) · [Checked export](../benchmarks/correction_rerank_export.py) |
| Safety and fault recovery | [Injection](../benchmarks/injection.py) · [Adaptive injection](../benchmarks/adaptive_injection.py) · [Daemon chaos](../benchmarks/daemon_chaos.py) |
| Web and desktop | [Browser tasks](../benchmarks/computer_use.py) · [WebArena-style tasks](../benchmarks/webarena_subset.py) · [OSWorld-style tasks](../benchmarks/desktop_osworld.py) |
| Workflow extraction and replay | [Capture](../benchmarks/workflow_from_browser.py) · [Replay](../benchmarks/workflow_replay.py) · [Selector drift](../benchmarks/workflow_drift.py) |
| Programmatic tool experiment | [Read projection](../benchmarks/read_batch.py) |
| Paired analysis | [Paired statistics](../benchmarks/stats.py) |

The [browser suite](../tests/test_live_workspace.py) and [worker crash tests](../tests/test_daemon.py) cover GUI reliability separately. The [CI workflow](../.github/workflows/ci.yml) runs a subset of checks. A script's presence here does not imply a completed live run.

## Source review notes

### Oh My Pi

Reviewed [can1357/oh-my-pi at 8eca0a4](https://github.com/can1357/oh-my-pi/tree/8eca0a42e7a72b444b1a8700d10cbc3249660643). Three choices are particularly relevant to Argo.

1. **Superseded reads.** The [pruner](https://github.com/can1357/oh-my-pi/blob/8eca0a42e7a72b444b1a8700d10cbc3249660643/packages/agent/src/compaction/pruning.ts) can group local reads by file and selector. A successful reread can replace an earlier result for the same key. A broader read must be complete to cover narrower selectors. A failed read cannot displace a success. Protection rules can preserve skill reads and cached prefixes. Argo's [microcompaction](../argo/core/context.py) uses recency and size. Try keyed replacement first on repeated reads in one task. Include partial, failed, truncated and changed-file reads plus a question that needs the earlier version. Keep the full transcript and tool pairs. Measure prompt tokens, cache hits and correct answers for current and historical questions.
2. **Progressive reduction and branches.** [Shake](https://github.com/can1357/oh-my-pi/blob/8eca0a42e7a72b444b1a8700d10cbc3249660643/packages/agent/src/compaction/shake.ts) ranks regions using recency and content kind or supplied relevance scores. [Branch summaries](https://github.com/can1357/oh-my-pi/blob/8eca0a42e7a72b444b1a8700d10cbc3249660643/packages/agent/src/compaction/branch-summarization.ts) capture work left behind during navigation. Compare deterministic reduction before summarization on the 16/24/32-step matrix. For Argo's worktrees, test handing a reviewer the rejected approach and its failing check, excluding unrelated child history.
3. **Edit conflicts.** [Hashline diagnostics](https://github.com/can1357/oh-my-pi/blob/8eca0a42e7a72b444b1a8700d10cbc3249660643/crates/edit/src/modes/hashline/mismatch.rs) and [recovery](https://github.com/can1357/oh-my-pi/blob/8eca0a42e7a72b444b1a8700d10cbc3249660643/crates/edit/src/modes/hashline/recovery.rs) handle stale line references. Argo's [edit_file](../argo/tools/files.py) requires unique text unless explicitly replacing all occurrences. Compare exact replacement with tagged anchors on duplicated text, shifted lines and conflicting edits. Require zero wrong-location writes before comparing retry cost.

**First experiment** · Start with superseded reads. It is possible to measure savings and lost evidence against the current transcript without changing the edit tool or granting the model control of the session log.

### OpenHands and Codex

The OpenHands SDK [pipeline](https://github.com/OpenHands/software-agent-sdk/blob/c9a010beedcf6ef7a843035ee733c75b7eebda49/openhands-sdk/openhands/sdk/context/condenser/pipeline_condenser.py) passes a view between stages and stops when a stage returns a condensation event. Its [summarizing condenser](https://github.com/OpenHands/software-agent-sdk/blob/c9a010beedcf6ef7a843035ee733c75b7eebda49/openhands-sdk/openhands/sdk/context/condenser/llm_summarizing_condenser.py) protects an initial prefix. Argo already has multiple reduction steps. Test each on the same transcript and record the stage that reduced it, preserved tool pairs and remaining prompt size.

Codex CLI's [asynchronous compaction](https://github.com/openai/codex/blob/a860020ec048e088a55172e5d9f138225d547ad4/codex-rs/core/src/session/async_compaction.rs) tracks history version, model, compaction hash and authentication owner. Completed usage can still count when the speculative result is discarded. If Argo trials OpenCode-style background compaction, switch models and mutate history while a summary is pending. Reject stale summaries and charge completed work once.

## Keeping this index current

When a reference changes a decision, add its primary link, review depth, Argo connection and evidence here. Pin the implementation inspected for new source reviews. When adding a benchmark, link its script above and record protocol, coverage and results in the benchmark log. Keep external scores separate from Argo runs.
