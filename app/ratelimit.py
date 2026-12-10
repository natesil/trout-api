"""Fixed-window rate limits: per client IP, plus one global cap across all clients.

A path can get its own limiter instead of the shared one, so traffic to it never
uses up the shared budget (the warehouse file, which DuckDB reads in many small
range requests).

Counts live in memory and reset each window, so memory stays bounded by the number
of distinct IPs seen in one minute. Fine for a single instance.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


class RateLimiter:
    def __init__(
        self,
        per_ip: int,
        global_limit: int,
        window_seconds: float = 60,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.per_ip = per_ip
        self.global_limit = global_limit
        self.window_seconds = window_seconds
        self.clock = clock
        self._window = -1
        self._ip_counts: dict[str, int] = {}
        self._total = 0

    def hit(self, ip: str) -> float | None:
        """Count a request. Returns None if allowed, else seconds until the window resets."""
        now = self.clock()
        window = int(now // self.window_seconds)
        if window != self._window:
            self._window, self._ip_counts, self._total = window, {}, 0

        if self._total >= self.global_limit or self._ip_counts.get(ip, 0) >= self.per_ip:
            return (window + 1) * self.window_seconds - now
        self._ip_counts[ip] = self._ip_counts.get(ip, 0) + 1
        self._total += 1
        return None


class RateLimitMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        limiter: RateLimiter,
        exempt: frozenset[str] = frozenset(),
        by_path: dict[str, RateLimiter] | None = None,
    ) -> None:
        self.app = app
        self.limiter = limiter
        self.exempt = exempt
        self.by_path = by_path or {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in self.exempt or scope["method"] == "OPTIONS":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        ip = request.client.host if request.client else "unknown"
        retry_after = self.by_path.get(scope["path"], self.limiter).hit(ip)
        if retry_after is None:
            await self.app(scope, receive, send)
            return
        response = JSONResponse(
            {"detail": "Rate limit exceeded. Try again shortly."},
            status_code=429,
            headers={"Retry-After": str(max(1, math.ceil(retry_after)))},
        )
        await response(scope, receive, send)
