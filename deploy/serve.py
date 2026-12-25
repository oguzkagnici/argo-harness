"""Private single-operator VM entry point. Secrets are mounted at runtime."""
from pathlib import Path

import uvicorn

from argo.config import load_config
from argo.server import create_app

secret = Path("/run/secrets")
key = (secret / "operator").read_text().strip()
provider = (secret / "provider").read_text().strip()
if len(key) < 32 or not provider or provider == key:
    raise SystemExit("Supply a distinct operator key of at least 32 characters and a provider key")
cfg = load_config({"workspace": "/workspace", "api_key": provider})
cfg.policy.read_outside_workspace = "deny"
cfg.policy.write_outside_workspace = "deny"
app = create_app(cfg, require_key=key, approvals="all")
uvicorn.run(app, host="0.0.0.0", port=3000, proxy_headers=False, access_log=False)
