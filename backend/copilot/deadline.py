"""Shared monotonic budgets for chat turns and synchronous source calls."""

import json
import math
import os
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from functools import wraps
from time import monotonic
from typing import Literal

deadline_monotonic = ContextVar("deadline_monotonic", default=float("inf"))
_DEFAULTS = {"turn": 180.0, "external": 15.0, "pdf": 60.0}


def timeout_for(tier: Literal["turn", "external", "pdf"]) -> float:
    default = _DEFAULTS[tier]
    try:
        seconds = float(os.getenv(f"COPILOT_TIMEOUT_{tier.upper()}_SECONDS", default))
    except ValueError:
        return default
    return seconds if math.isfinite(seconds) and seconds > 0 else default


@contextmanager
def deadline_scope(seconds: float) -> Iterator[None]:
    token = deadline_monotonic.set(min(deadline_monotonic.get(), monotonic() + seconds))
    try:
        yield
    finally:
        deadline_monotonic.reset(token)


def turn_deadline(generate):
    """Keep one deadline across yields, even when a different worker closes the stream."""

    @wraps(generate)
    def scoped(*args, **kwargs):
        with deadline_scope(timeout_for("turn")):
            context = copy_context()
        events = generate(*args, **kwargs)
        try:
            while True:
                try:
                    event = context.run(next, events)
                except StopIteration as done:
                    return done.value
                yield event
        finally:
            context.run(events.close)

    return scoped


def remaining(cap):
    left = min(cap, deadline_monotonic.get() - monotonic())
    if left <= 0:
        raise TimeoutError("source deadline")
    return left


def post_json(client, url, *, cap=None, **kwargs):
    if deadline_monotonic.get() == float("inf"):
        if cap is not None:
            kwargs["timeout"] = cap
        response = client.post(url, **kwargs)
        response.raise_for_status()
        return response.json()
    if cap is None:
        cap = client.timeout.read if client.timeout.read is not None else float("inf")
    with client.stream("POST", url, timeout=remaining(cap), **kwargs) as response:
        response.raise_for_status()
        body = bytearray()
        for chunk in response.iter_bytes():
            remaining(cap)
            if len(body) + len(chunk) > 8 * 1024 * 1024:
                raise ValueError("too_large")
            body.extend(chunk)
        return json.loads(body)
