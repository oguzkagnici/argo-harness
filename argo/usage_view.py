"""Aggregate the selected project's recent recorded responses, without guessing provider identity."""
import json
import math

from .core.observability import model_rates, usage_fields
from .core.security import redact_text
from .recall import _open, _sources


def _row(label):
    return dict(label=label, calls=0, tokens=0, priced_usd=0.0, unpriced=0)


def _provider(event, model):
    if event.get("provider_label"):
        return event["provider_label"]
    if model.startswith("provider://"):
        alias = model.removeprefix("provider://").partition("/")[0]
        if alias and alias not in ("alternate", "reserve"):
            return alias
    return "Unattributed"


def _estimate(model, prices, tokens, prompt, completion):
    if not tokens or tokens != prompt + completion:
        return None
    rates = model_rates(model, prices)
    amount = 0.0
    for field, count in (("input", prompt), ("output", completion)):
        if count:
            try:
                rate = float(rates[field])
                if not math.isfinite(rate) or rate < 0:
                    return None
                amount += rate * count
            except (KeyError, TypeError, ValueError, OverflowError):
                return None
    return amount / 1_000_000 if math.isfinite(amount) and amount else None


def usage_view(directory, prices):
    total = _row("Recorded usage")
    models, providers, sessions = {}, {}, []
    seen = set()
    result = {"total": total, "sessions": sessions, "partial": False}
    paths = _sources(directory, result)
    result["partial"] |= len(paths) > 30
    remaining = 16 << 20
    for _, path in paths[:30]:
        if remaining <= 0:
            result["partial"] = True
            break
        try:
            with _open(path) as stream:
                raw = stream.read(remaining + 1)
        except OSError:
            result["partial"] = True
            continue
        if len(raw) > remaining:
            result["partial"] = True
            break
        remaining -= len(raw)
        session = _row(path.stem)
        sessions.append(session)
        titled = False
        for line in raw.splitlines():
            try:
                event = json.loads(line)
                if not isinstance(event, dict):
                    raise ValueError
                if event.get("type") == "run_start" and not titled:
                    session["label"] = redact_text(str(event.get("task") or path.stem))[:120]
                    titled = True
                if event.get("type") != "usage":
                    continue
                attempt = event.get("usage_id")
                if attempt and attempt in seen:
                    continue
                model = event.get("model") or "Unattributed"
                provider = _provider(event, model)
                if not isinstance(provider, str) or not isinstance(model, str):
                    raise ValueError
                prompt, completion, tokens = usage_fields(event)
                if min(prompt, completion, tokens) < 0:
                    raise ValueError
                tokens = tokens or prompt + completion
                price = _estimate(event.get("model"), prices, tokens, prompt, completion)
                if attempt:
                    seen.add(attempt)
            except (ValueError, TypeError, OverflowError, AttributeError, RecursionError):
                result["partial"] = True
                continue
            model = redact_text(model)
            provider = redact_text(provider)
            for row in (total, session, models.setdefault(model, _row(model)),
                        providers.setdefault(provider, _row(provider))):
                row["tokens"] += tokens
                row["calls"] += 1
                if price is None:
                    row["unpriced"] += 1
                else:
                    row["priced_usd"] += price
    for key, rows in (("models", models), ("providers", providers)):
        result[key] = sorted(rows.values(), key=lambda row: -row["tokens"])
    return result
