"""Thread-safe sliding-window per-IP rate limiter as pure ASGI middleware."""

from __future__ import annotations

import json
import math
import threading
import time
from collections import deque
from typing import Any, Callable

_GUARDED_POST_PATHS: dict[str, str] = {
    "/api/extract": "extract",
    "/api/harvesters/run": "harvester",
    "/api/harvesters/jobs/start": "harvester",
}

_MAX_TRACKED_KEYS = 4096


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter keyed by (bucket, client_ip)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: dict[tuple[str, str], deque[float]] = {}

    def check(
        self,
        bucket: str,
        client_ip: str,
        limit: int,
        window_seconds: float = 60.0,
    ) -> tuple[bool, int, int]:
        """Check and consume one token.

        Returns ``(allowed, remaining, retry_after_seconds)``.
        """
        effective_limit = max(1, limit)
        now = self._clock()
        cutoff = now - window_seconds
        key = (bucket, client_ip)

        with self._lock:
            dq = self._buckets.get(key)
            if dq is None:
                if len(self._buckets) >= _MAX_TRACKED_KEYS:
                    self._prune_stale_locked(cutoff)
                dq = deque()
                self._buckets[key] = dq

            while dq and dq[0] <= cutoff:
                dq.popleft()

            if len(dq) >= effective_limit:
                oldest = dq[0]
                retry_after = max(1, int(math.ceil(window_seconds - (now - oldest))))
                return False, 0, retry_after

            dq.append(now)
            remaining = max(0, effective_limit - len(dq))
            return True, remaining, 0

    def _prune_stale_locked(self, cutoff: float) -> None:
        stale_keys = [
            key
            for key, dq in self._buckets.items()
            if not dq or dq[-1] <= cutoff
        ]
        for key in stale_keys:
            del self._buckets[key]


def extract_client_ip(scope: dict[str, Any], trust_proxy_headers: bool) -> str:
    """Extract client IP, trusting X-Forwarded-For only when explicitly enabled."""
    if trust_proxy_headers:
        for raw_key, raw_val in scope.get("headers") or ():
            if raw_key.lower() == b"x-forwarded-for":
                decoded = raw_val.decode("latin-1").strip()
                if decoded:
                    first_hop = decoded.split(",", 1)[0].strip()
                    if first_hop:
                        return first_hop

    client = scope.get("client")
    if isinstance(client, (tuple, list)) and client and client[0]:
        return str(client[0])
    return "unknown"


class RateLimitMiddleware:
    """Pure ASGI middleware applying per-IP rate limits to expensive POST routes."""

    def __init__(
        self,
        app: Any,
        *,
        enabled: bool = True,
        extract_per_min: int = 20,
        harvester_per_min: int = 30,
        trust_proxy_headers: bool = False,
        limiter: SlidingWindowRateLimiter | None = None,
    ) -> None:
        self.app = app
        self.enabled = enabled
        self.limits = {
            "extract": max(1, extract_per_min),
            "harvester": max(1, harvester_per_min),
        }
        self.trust_proxy_headers = trust_proxy_headers
        self.limiter = limiter or SlidingWindowRateLimiter()

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Callable[[], Any],
        send: Callable[[dict[str, Any]], Any],
    ) -> None:
        if not self.enabled or scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        method = str(scope.get("method", "")).upper()
        path = str(scope.get("path", "")).rstrip("/") or "/"
        bucket = _GUARDED_POST_PATHS.get(path) if method == "POST" else None
        if bucket is None:
            await self.app(scope, receive, send)
            return

        limit = self.limits[bucket]
        client_ip = extract_client_ip(scope, self.trust_proxy_headers)
        allowed, remaining, retry_after = self.limiter.check(bucket, client_ip, limit)

        if not allowed:
            body = json.dumps(
                {
                    "error": {
                        "code": "RATE_LIMITED",
                        "message": "Rate limit exceeded. Please retry shortly.",
                    }
                }
            ).encode("utf-8")
            headers = [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("latin-1")),
                (b"retry-after", str(retry_after).encode("latin-1")),
                (b"x-ratelimit-limit", str(limit).encode("latin-1")),
                (b"x-ratelimit-remaining", b"0"),
            ]
            await send(
                {
                    "type": "http.response.start",
                    "status": 429,
                    "headers": headers,
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        async def send_with_rate_headers(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                raw_headers: list[tuple[bytes, bytes]] = list(
                    message.get("headers", [])
                )
                raw_headers.append(
                    (b"x-ratelimit-limit", str(limit).encode("latin-1"))
                )
                raw_headers.append(
                    (b"x-ratelimit-remaining", str(remaining).encode("latin-1"))
                )
                message = {**message, "headers": raw_headers}
            await send(message)

        await self.app(scope, receive, send_with_rate_headers)
