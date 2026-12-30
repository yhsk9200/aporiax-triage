"""Thread-safe sliding-window rate limiter and client IP extraction for public triage."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable

from fastapi import Request


def extract_client_ip(request: Request) -> str:
    """Extract the client IP from Cloudflare, proxy headers, or direct connection."""
    cf_ip = request.headers.get("CF-Connecting-IP", "").strip()
    if cf_ip:
        return cf_ip

    xff = request.headers.get("X-Forwarded-For", "").strip()
    if xff:
        first_ip = xff.split(",")[0].strip()
        if first_ip:
            return first_ip

    if request.client and request.client.host:
        return request.client.host

    return "unknown"


class TriageRateLimiter:
    """Thread-safe sliding-window rate limiter enforcing per-IP/minute and global/day caps."""

    WINDOW_IP_SEC = 60.0
    WINDOW_GLOBAL_SEC = 86400.0

    def __init__(
        self,
        per_ip_per_minute: int = 6,
        global_per_day: int = 150,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.per_ip_per_minute = per_ip_per_minute
        self.global_per_day = global_per_day
        self._clock = clock
        self._lock = threading.Lock()
        self._ip_windows: dict[str, deque[float]] = defaultdict(deque)
        self._global_window: deque[float] = deque()

    def check_and_record(self, client_ip: str) -> tuple[bool, int, str]:
        """Check rate limits for client_ip and record timestamp if allowed."""
        ip_key = (client_ip or "unknown").strip() or "unknown"
        now = self._clock()

        with self._lock:
            ip_q = self._ip_windows[ip_key]
            while ip_q and (now - ip_q[0]) >= self.WINDOW_IP_SEC:
                ip_q.popleft()

            while self._global_window and (now - self._global_window[0]) >= self.WINDOW_GLOBAL_SEC:
                self._global_window.popleft()

            if self.per_ip_per_minute > 0 and len(ip_q) >= self.per_ip_per_minute:
                retry_after = max(1, int(self.WINDOW_IP_SEC - (now - ip_q[0])) + 1)
                return (
                    False,
                    retry_after,
                    (
                        f"요청이 너무 많습니다. {retry_after}초 후 다시 시도해 주세요. "
                        f"(공개 데모 IP당 분당 {self.per_ip_per_minute}회 제한)"
                    ),
                )

            if self.global_per_day > 0 and len(self._global_window) >= self.global_per_day:
                retry_after = max(
                    1, int(self.WINDOW_GLOBAL_SEC - (now - self._global_window[0])) + 1
                )
                return (
                    False,
                    retry_after,
                    "공개 데모 일일 AI 분석 한도에 도달했습니다. 잠시 후 다시 시도해 주세요.",
                )

            ip_q.append(now)
            self._global_window.append(now)
            return True, 0, ""
