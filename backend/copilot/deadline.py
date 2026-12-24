"""One monotonic budget for each synchronous source call."""

import json
from contextvars import ContextVar
from time import monotonic

deadline_monotonic = ContextVar("deadline_monotonic", default=float("inf"))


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
