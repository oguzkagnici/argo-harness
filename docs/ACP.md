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
| JetBrains AI Chat or another compatible editor | Argo | [Local v1 preview](../argo/acp_agent.py) with streaming text, cancellation and multiple turns per session. JetBrains compatibility awaits a real IDE test. |
| Argo workspace | External coding agents | Future persistent sessions with progress, cancellation and explicit permission decisions. Captain would still schedule tasks and verify results. |

The [current tests](../tests/test_external.py) use a subprocess fixture.
They cover completion, permission refusal, session mismatch, timeout and
disconnect. They do not establish compatibility with a particular IDE.

## Local editor preview

Install with `python -m pip install '.[acp]'` from the repository. Configure
your provider through the normal Argo configuration. Run
`argo acp --workspace /absolute/path/to/project` from an ACP client.
In [JetBrains AI Chat](https://www.jetbrains.com/acp/) use Add Custom Agent.
Merge the following entry into the existing
[agent configuration](https://www.jetbrains.com/help/ai-assistant/acp.html#add-custom-agent),
replacing both paths. No hosted service or JetBrains AI subscription is required.

```json
{
  "agent_servers": {
    "Argo": {
      "command": "/absolute/path/to/argo",
      "args": ["acp", "--workspace", "/absolute/path/to/project"]
    }
  }
}
```

Use a trusted editor and repository. The requested directory must match
the configured root. Only text, file reads, directory listings and current
session history are supported. Client-supplied MCP servers and extra roots
are rejected. The agent writes local logs, memory and usage records and
can send file contents to the configured provider. A session ID is valid
only on its original connection. Logs persist after disconnect.

The [Python SDK](https://agentclientprotocol.com/libraries/python) 1.1.0 uses v1.
The [stdio test](../tests/test_acp_agent.py) verifies v1 selection, rejection
of another root, two-turn continuity, visible text and cancellation using
deterministic inference. After cancellation the next prompt sees only completed
turns. Closing stdin mid-stream exits the process. A new agent using the same
data directory rejects the old ID and starts a clean session. The Argo client also completed one synthetic live
turn against the Argo agent and Evren DeepSeek V4.1 Flash. A real IDE,
tool progress, durable session reattachment and [v2](https://agentclientprotocol.com/protocol/v2/migration)
remain follow-up work.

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
