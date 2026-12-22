"""Admission controls for paid browser and API reviews."""

import os
from collections import deque
from contextlib import contextmanager
from datetime import UTC, datetime
from threading import BoundedSemaphore, Lock
from time import monotonic
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException


def positive_setting(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if value < 1:
        raise ValueError(f"{name} must be positive")
    return value


class ReviewLimits:
    """One worker owns the minute windows and concurrency slots."""

    def __init__(self, hosted: bool):
        self.enabled = (
            os.getenv("REVIEWS_ENABLED", "false" if hosted else "true").lower()
            == "true"
        )
        self.active = hosted or os.getenv("REVIEW_LIMITS", "").lower() == "true"
        self.slots = BoundedSemaphore(positive_setting("MAX_CONCURRENT_REVIEWS", 2))
        self.minute = positive_setting("REVIEWS_PER_MINUTE", 6)
        self.session = positive_setting("SESSION_REVIEWS_PER_MINUTE", 4)
        self.daily = positive_setting("REVIEWS_PER_DAY", 25)
        self.lock = Lock()
        self.recent = deque()
        self.day = None
        self.count = 0
        self.url = os.getenv("UPSTASH_REDIS_REST_URL", "").rstrip("/")
        self.token = os.getenv("UPSTASH_REDIS_REST_TOKEN", "")
        if self.url or self.token:
            endpoint = urlsplit(self.url)
            if not (
                self.token
                and endpoint.scheme == "https"
                and endpoint.hostname
                and endpoint.hostname.endswith(".upstash.io")
                and not endpoint.username
                and not endpoint.path
                and not endpoint.query
                and not endpoint.fragment
            ):
                raise ValueError(
                    "Configure both the Upstash HTTPS REST endpoint and token"
                )

    def reserve_daily(self, day: str):
        # INCR is atomic across restarts and overlapping deployments. No private data.
        try:
            key = f"regcf:reviews:{day}"
            response = httpx.post(
                self.url + "/pipeline",
                headers={"Authorization": f"Bearer {self.token}"},
                json=[["INCR", key], ["EXPIRE", key, 172800]],
                timeout=3,
                follow_redirects=False,
            )
            response.raise_for_status()
            increment, expiry = response.json()
            count = increment["result"]
            if type(count) is not int or count < 1 or expiry["result"] != 1:
                raise ValueError("Invalid quota response")
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise HTTPException(
                503, "Review quota unavailable. Try again later."
            ) from None
        if count > self.daily:
            raise HTTPException(
                429, "Daily review limit reached. Try again tomorrow (UTC)."
            )

    def reserve(self, session: str):
        with self.lock:
            now = monotonic()
            day = datetime.now(UTC).date().isoformat()
            if day != self.day:
                self.day, self.count = day, 0
            while self.recent and self.recent[0][0] <= now - 60:
                self.recent.popleft()
            if not self.url and self.count >= self.daily:
                raise HTTPException(
                    429, "Daily review limit reached. Try again tomorrow (UTC)."
                )
            if (
                len(self.recent) >= self.minute
                or sum(key == session for _, key in self.recent) >= self.session
            ):
                raise HTTPException(429, "Review limit reached. Try again in a minute.")
            self.recent.append((now, session))
            self.count += 1
        if self.url:
            self.reserve_daily(day)

    @contextmanager
    def admit(self, session: str, k: int):
        if not self.enabled:
            raise HTTPException(503, "Reviews are paused.")
        if not self.active:
            yield
            return
        if k > 3:
            raise HTTPException(
                422, "Public reviews allow at most three paragraphs per search."
            )
        if not self.slots.acquire(blocking=False):
            raise HTTPException(429, "All reviewers are busy. Try again shortly.")
        try:
            self.reserve(session)
            yield
        finally:
            self.slots.release()
