# Agent Client Protocol in Argo

[ACP](https://agentclientprotocol.com/get-started/introduction) gives an editor or
other client a common interface to a coding agent. For local use the client
launches the agent and exchanges JSON-RPC messages over standard input and
output. MCP connects agents to tools and resources. Argo's model router
selects inference providers. Each interface solves a different problem.

## Two directions for Stage 8

| Client | Agent | Status |
|---|---|---|
| Argo CLI | An installed ACP executable | [One-turn v1 preview](../argo/external.py). Initializes a session, sends text, collects answer chunks and declines permission requests. No client file or terminal capabilities. |
| JetBrains AI Chat or another compatible editor | Argo | Proposed local `argo acp` command. The editor could use Argo's configured models, tools and context management directly. |
| Argo workspace | External coding agents | Future persistent sessions with progress, cancellation and explicit permission decisions. Captain would still schedule tasks and verify results. |

The [current tests](../tests/test_external.py) use a subprocess fixture.
They cover completion, permission refusal, session mismatch, timeout and
disconnect. They do not establish compatibility with a particular IDE.

## First experiment

1. Evaluate the [Python SDK](https://agentclientprotocol.com/libraries/python)
   against the [v1 and v2 migration guide](https://agentclientprotocol.com/protocol/v2/migration).
   Keep the existing v1 client working. Negotiate only supported versions and
   features. Keep diagnostics off stdout.
2. Expose a local read-only Argo agent over stdio. Bind each session to an
   operator-approved workspace, stream text and tool progress, and propagate
   cancellation. Reject unsupported operations. Keep credentials in Argo's
   existing local configuration.
3. Use [JetBrains AI Chat](https://www.jetbrains.com/acp/) → Add Custom Agent.
   [JetBrains documents](https://www.jetbrains.com/help/ai-assistant/acp.html#add-custom-agent)
   a local command in `~/.jetbrains/acp.json`. No public registry entry,
   hosted service or JetBrains AI subscription is required. An organization's
   IDE policy may restrict custom agents.
4. Compare the same two-turn task in the CLI and IDE with a deterministic
   provider. Check session continuity, time to first text, tool events,
   cancellation during generation, process cleanup and one execution per
   authorized call. Test denial, cross-workspace access and disconnects
   before allowing writes. Verify against a real IDE before claiming support.

## Account and security boundaries

Argo is for noncommercial use. An agent may offer its own
[authentication](https://agentclientprotocol.com/protocol/v1/authentication).
ACP grants no subscription rights and cannot guarantee which allowance a
provider uses. Preserve unknown usage as unknown. Require explicit consent
before any switch to metered API access.

[ACP does not sandbox a process](https://agentclientprotocol.com/protocol/v1/security).
Declining a permission request cannot prevent an executable from using its
own OS privileges. Use trusted binaries, restrict inherited credentials and
isolate external workers before enabling unattended delegation.
