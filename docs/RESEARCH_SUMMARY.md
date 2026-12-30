# What Argo borrowed and why

Based on [main at ae95484](https://github.com/oguzkagnici/argo-harness/tree/ae95484).
The [research bibliography](RESEARCH.md#12-sources) and [reference index](REFERENCES.md) list original sources and review methods.
The [decision log](DECISIONS.md) explains individual choices. This guide follows
a task through Argo and distinguishes implemented behavior, optional experiments
and ideas still under study. A design influence does not imply shared code or a
performance advantage over the source project.

See also the [Moonship and Letta review](MOONSHIP.md) for desktop attention, Claude CLI integration, worker collaboration and runtime tradeoffs under consideration.

## How a task moves through Argo

| What the user needs | Research or project influence | What Argo does |
|---|---|---|
| Act on a request | ReAct, CodeAct, Claude Code and Codex | The [agent loop](../argo/core/agent.py) alternates model decisions with typed tools and observations. Planning, code execution, permissions and progress checks live around that loop. |
| Fit results into context | DeepSeek Harness and OpenCode | Argo [keeps whole ranked items](../argo/tools/base.py) where possible, shows omission counts, saves large outputs for rereading and [tracks context usage](../argo/core/context.py). OpenCode's background summaries remain a comparison idea. |
| Continue a long task | MemGPT, Anthropic's long-running agent work and Lost in the Middle | Argo reduces old tool outputs, summarizes older turns, preserves literal facts and writes a [handoff](OPERATIONS.md#supervisor-continuity) when a reset is necessary. A supervisor can retrieve bounded excerpts from the same session. This does not wake a previous supervisor. |
| Remember across tasks | Generative Agents, Hermes, Letta sleep-time compute and Anthropic Dreams | [Memory](../argo/memory) combines retrieval with recency and importance signals. Offline consolidation turns experience into reusable notes. A second consolidation pass is optional. |
| Find and substantiate an answer | BM25, reciprocal rank fusion, Qwen reranking, ALCE and FEVER | Argo combines lexical and dense results, reranks a shortlist and ties report claims to a [source ledger](DEEP_RESEARCH.md). A valid source ID alone cannot establish that a source supports the claim. |
| Delegate changes safely | Anthropic's generator and evaluator pattern, Agentless and LangGraph state | A child can edit an isolated Git worktree. A read-only reviewer can request repairs. [Explicit acceptance criteria](OPERATIONS.md#pass-explicit-requirements-to-a-child) travel through review and handoff without granting permissions. Competing patches remain opt-in. |
| Resume after an interruption | LangGraph, Temporal, SQLite, transactional outbox patterns and NanoCode | The [daemon](../argo/daemon.py) records checkpoints and child outcomes. A missing event cursor triggers a fresh snapshot. If an approval response is lost, the workspace reads the decision before taking further action. This cannot guarantee exactly-once effects on arbitrary services. |
| Choose a provider | Amp, LiteLLM, RouteLLM and FrugalGPT | [Connections](CONNECTIONS.md) support explicit model choices, fallback, capacity limits and task preferences. Provider rate headers are observations. They do not establish a user's remaining subscription allowance. |

## What shaped the desktop workspace

- **Claude Code Projects and Capy** inspired [projects and Captains](PROJECTS.md).
  A project scopes conversations and recall. A Captain coordinates a reviewed
  task graph. Creating a project does not start a supervisor or grant access.
- **Paseo, Turnstone and Antigravity** informed session switching, specialist
  identity and supervision. The [mission view](gui/README.md#mission-view)
  shows prerequisites, direct links to blockers, recorded model usage and
  estimates when prices are known. Specialist conversations stay private.
- **OpenBot** informed [structured questions](OPERATIONS.md#durable-daemon-questions)
  and visible wait reasons. An explicit event drives the inbox. Answering a
  question cannot approve a tool call.
- **ChatGPT desktop, Claude desktop, Apple and the [spacing audit](gui/REFERENCES.md#spacing-and-navigation-audit)**
  informed the floating composer, layered surfaces, aligned navigation and
  restrained selection states. The target is a resizable desktop window.
- **T3 Code and Oh My Pi** helped separate account identity, sign-in,
  provider transport and plan entitlement. The [access matrix](SUBSCRIPTIONS.md)
  distinguishes local previews from verified access. [ACP](ACP.md) connects
  an editor to an agent. MCP connects the agent to tools.

## Where measurements changed a decision

| Comparison | What happened | Decision |
|---|---|---|
| [Explicit requirements](../benchmarks/README.md#delegated-requirements-and-conversation-layout) | Both requirements reached 21/21 scripted checkpoints with a list and 8/21 in prose. | Preserve an explicit list. These correlated checks measure delivery. |
| [Automatic selection](../benchmarks/README.md#live-criteria-selection) | Across five completed pairs, false approvals fell from 2/2 to 0/2, but correct approvals also fell from 2/3 to 1/3. One pair was incomplete. | Keep selection experimental. A reviewer that rejects more patches can still reject good work. |
| [Specialist memory](../benchmarks/README.md#specialist-memory) | Shared and scoped stores each retrieved a labeled turn in 385/479 eligible oracle histories. | Offer scoped memory. This checks retrieval parity, not answer quality. |
| [Routing](../benchmarks/README.md#live-paired-routing) | The eight-input pilot found no advantage over the best fixed model. | Retain explicit routes and gather more held-out tasks before changing defaults. |
| [Desktop missions](../benchmarks/README.md#mission-visibility-and-visual-regression) | Moving the inspector below the compact graph put the first blocker in view in 4/4 layouts, up from 2/4. | Keep the compact layout. Human task completion time remains unmeasured. |

The [benchmark inventory](REFERENCES.md#benchmark-coverage) separates runs
using external data such as HumanEval, SWE-bench Lite, BEIR, BFCL and
LongMemEval from local tasks inspired by AgentDojo, WebArena, OSWorld,
GAIA and BrowseComp. Argo's crash tests are independent of the published
Chaos Monkey for Coding Agents results.

## What to investigate next

1. **Verify provider changes against real accounts.**
   [PR #2](https://github.com/oguzkagnici/argo-harness/pull/2) adds
   account logins and Anthropic Messages support. Check streamed tool calls,
   cancellation, credential isolation and usage accounting. Record real
   account checks separately from fixtures. API support alone does not
   establish Claude subscription access.
2. **Check what a summary got wrong.** [Vercel fx and Microsoft FreeHand](HARNESS_RECOVERY.md)
   suggest two different approaches. The [offline comparison](../benchmarks/README.md#summary-evidence-and-desktop-controls)
   supports an opt-in checker for stale
   values and failed calls reported as successes. Test natural summaries
   against the fact ledger. Measure missed errors, false alarms and
   tokens spent rereading. Leave transcript editing and [Oh My Pi pruning](REFERENCES.md#oh-my-pi)
   for separate trials.
3. **Check desktop usability.** The [desktop controls](gui/README.md#desktop-controls)
   now include keyboard navigation to blocked tasks and resizable panels.
   Measure how readily operators discover the shortcut and recover focus
   when a task changes while they are reading.

[Pi Roam](PROJECTS.md#pi-roam-and-collaborative-sessions), Herdr, Orca and Rex
remain useful references for shared sessions, reconnection and remote control.
Argo has [limited guest collaboration](OPERATIONS.md#collaborate-on-a-single-session).
Shared execution authority and hosted multi-user workspaces remain separate proposals.

## Repository follow-ups under study

The [DeepSeek Superagent review](DSH_SUPERAGENT.md) separates incoming
events, conversations, goals and attempts. Existing Argo hooks deduplicate
active work. A future connector could preserve distinct follow-ups and
route them to the responsible worker without treating related comments
as authorization. The local webhook probe documents the current baseline.
