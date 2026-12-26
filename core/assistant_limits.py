"""Capacity guards for AI Sahayak.

One agent turn can occupy a web worker for up to two minutes, so without a
ceiling a handful of simultaneous questions — or one stuck loop — can starve
the rest of the shop app and run up the Gemini bill. Two independent guards:

* **Concurrency slots** cap how many turns run at once across the whole app.
  Excess requests are refused immediately ("AI busy") instead of queueing up
  behind a worker that is already busy.
* **A per-business rate limit** caps how many turns one shop may start per
  minute.

Both are counted in the Django cache, so with Redis configured (as in
production) the limits hold across every gunicorn worker; with the local-memory
cache they degrade to per-process, which is correct for a single-process dev
server. Slots carry a TTL, so a worker that dies mid-turn frees its slot
instead of leaking it forever.
"""
from __future__ import annotations

import time
from contextlib import contextmanager

from django.conf import settings
from django.core.cache import cache

# Cache key prefixes. Versioned so a future change in meaning cannot be
# confused with counters left over from a running deploy.
_SLOT_KEY = "assistant:v1:slot:{index}"
_RATE_KEY = "assistant:v1:rate:{business_id}:{window}"

_WINDOW_SECONDS = 60


class AssistantBusy(RuntimeError):
    """Every concurrency slot is taken right now."""


class AssistantRateLimited(RuntimeError):
    """This business has started too many turns in the current window."""

    def __init__(self, retry_after: int):
        self.retry_after = retry_after
        super().__init__(f"Rate limit reached; retry in {retry_after}s.")


def _limit(name: str, default: int) -> int:
    """Read a positive integer limit from settings; 0 or less disables it."""
    try:
        return int(getattr(settings, name, default) or 0)
    except (TypeError, ValueError):
        return default


def _slot_ttl() -> int:
    """How long a slot may stay held before it is assumed abandoned."""
    from core.agent_runner import _TURN_TIMEOUT

    return int(_TURN_TIMEOUT) + 30


def check_rate_limit(business_id: int) -> None:
    """Count one turn for this business, or raise ``AssistantRateLimited``."""
    limit = _limit("ASSISTANT_RATE_LIMIT_PER_MINUTE", 0)
    if limit <= 0:
        return

    now = time.time()
    window = int(now // _WINDOW_SECONDS)
    key = _RATE_KEY.format(business_id=int(business_id), window=window)

    # `add` only creates the counter when it is missing, so concurrent workers
    # all end up incrementing the same one.
    cache.add(key, 0, timeout=_WINDOW_SECONDS * 2)
    try:
        used = cache.incr(key)
    except ValueError:
        # The key expired between `add` and `incr`; this turn starts the next one.
        cache.set(key, 1, timeout=_WINDOW_SECONDS * 2)
        used = 1

    if used > limit:
        retry_after = max(1, int(_WINDOW_SECONDS - (now % _WINDOW_SECONDS)))
        raise AssistantRateLimited(retry_after)


@contextmanager
def capacity_slot():
    """Hold one of the app's concurrency slots for the duration of a turn.

    Raises ``AssistantBusy`` straight away when none is free — the caller should
    tell the shopkeeper to try again rather than wait.
    """
    limit = _limit("ASSISTANT_MAX_CONCURRENT_TURNS", 0)
    if limit <= 0:
        yield
        return

    ttl = _slot_ttl()
    for index in range(limit):
        key = _SLOT_KEY.format(index=index)
        if cache.add(key, 1, timeout=ttl):
            try:
                yield
            finally:
                cache.delete(key)
            return

    raise AssistantBusy("All AI Sahayak slots are busy.")
