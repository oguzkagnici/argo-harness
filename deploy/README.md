# Private single-operator deployment

Run on an existing, dedicated Linux VM with Docker Compose. The operator owns
the VM, provider account and data. There is no provisioning, hosted relay,
public endpoint, shared billing or managed credential service. A chat is tied
to its browser connection. A running container does not make a chat durable.
This package runs the HTTP service only. Keep background jobs on a separately
supervised worker and do not share SQLite volumes between hosts.

1. Create two separate files outside the checkout in a private directory.
   Generate a random operator key with `openssl rand -hex 32`. Supply your
   provider API key in the other file. Mount read-only and grant read access to
   the container's UID 10001. Compose file-backed secrets use host filesystem
   permissions. Verify user namespace mapping on rootless Docker.
2. Set these variables on the host and run from the repository root.

```sh
export ARGO_OPERATOR_FILE=/secure/argo/operator
export ARGO_PROVIDER_FILE=/secure/argo/provider
export ARGO_BASE_URL=https://api.openai.com/v1
export ARGO_MODEL=gpt-4o-mini
docker compose -f deploy/compose.yaml up -d --build
docker compose -f deploy/compose.yaml ps
```

3. On your laptop, forward the private port with
   `ssh -N -L 3000:127.0.0.1:3000 user@your-vm`. Open
   `http://127.0.0.1:3000/ui` and unlock with the operator key. Do not expose
   the port publicly. Keep the Compose network private and install Docker
   security updates. Connection management and guest sharing are off.
4. Use `docker compose -f deploy/compose.yaml down` to stop. Named volumes
   retain state and workspace files. Back up both. The VM remains billable.

The non-root container drops capabilities, uses a read-only root filesystem,
limits CPU, memory and process count, and requires approval for mutating tools.
Review proposed commands carefully. Code that runs inside this container
can access its network and process-readable secrets. Use a restricted provider
key, spending limits and an isolated VM. This package cannot isolate tenants.

A private build network may supply its CA bundle as an optional BuildKit
secret named `ca_bundle`. The smoke test used disposable keys, verified 401
without a bearer, created a project, restarted the service and verified the
same project persisted. No live model call or public cloud deployment was made.
