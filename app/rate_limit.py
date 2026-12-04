"""
Author: Luke Vogel

In-memory sliding-window rate limiting.

Login and registration are limited per client IP address to slow down password guessing and
account spam. Chat is limited per customer so one account cannot flood the AI. Requests over
the limit get a 429 "rate_limited" error with a Retry-After header.

The limiter keeps its counters in process memory, which is correct for a single app instance.
Running several instances behind a load balancer needs a shared store such as Redis; that is
listed in TECH_DEBT.md.
"""

import math
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable

from fastapi import Request

from app.config import RateLimit
from app.errors import RateLimitedError


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, rule: RateLimit) -> None:
        """Record one request for `key`, or raise RateLimitedError if it is over the limit."""
        now = self._clock()
        with self._lock:
            hits = self._hits[key]
            while hits and hits[0] <= now - rule.window_seconds:
                hits.popleft()
            if len(hits) >= rule.limit:
                retry_after = max(1, math.ceil(hits[0] + rule.window_seconds - now))
                raise RateLimitedError(
                    "Too many requests. Please wait and try again.", retry_after=retry_after
                )
            hits.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def limit_by_ip(request: Request, name: str, rule: RateLimit) -> None:
    request.app.state.rate_limiter.check(f"{name}:{client_ip(request)}", rule)


def limit_by_user(request: Request, name: str, user_id: str, rule: RateLimit) -> None:
    request.app.state.rate_limiter.check(f"{name}:{user_id}", rule)
