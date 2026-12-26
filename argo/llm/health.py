"""Short-lived hints shared by managed turns on a single server event loop."""
import time
from contextlib import contextmanager

import httpx

from .capacity import CapacityExceeded


@contextmanager
def admission(state, estimate):
    if state is None:
        yield
        return
    now = time.time()
    if state.get("open_until", 0) > now or state.get("probing"):
        raise CapacityExceeded("circuit open")
    if 0 <= now - state.get("observed_at", 0) < 60:
        if "requests" in state and state["requests"] <= state.get("active", 0):
            raise CapacityExceeded("reported request limit")
        if "tokens" in state and state["tokens"] < estimate + state.get("reserved", 0):
            raise CapacityExceeded("reported token limit")
    probe = "open_until" in state
    if probe:
        state["probing"] = True
    state["active"] = state.get("active", 0) + 1
    state["reserved"] = state.get("reserved", 0) + estimate
    try:
        yield
    except Exception as exc:
        if (getattr(exc, "status", None) in (500, 502, 503, 504)
                or isinstance(exc.__cause__, httpx.TransportError)):
            state["failures"] = state.get("failures", 0) + 1
            if state["failures"] >= 3:
                state["open_until"] = time.time() + 30
        raise
    finally:
        if probe:
            state.pop("probing", None)
        state["active"] -= 1
        state["reserved"] -= estimate


def succeeded(state):
    if state is not None:
        state.pop("failures", None)
        state.pop("open_until", None)
        state["success_at"] = time.time()
