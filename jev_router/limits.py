"""How many questions this process takes: per minute, and at once."""

import math
import time
from collections import deque

WINDOW = 60.0


class Refused(Exception):
    def __init__(self, reason, message, retry_after):
        super().__init__(message)
        self.reason, self.message, self.retry_after = reason, message, retry_after


class Limits:
    """One event loop uses this, and nothing here awaits, so a check and its count are one step."""

    def __init__(self, per_minute=30, active=4, clock=time.monotonic):
        self.per_minute, self.max_active, self.clock = per_minute, active, clock
        self.active = 0
        self.arrivals = deque()

    def enter(self):
        now = self.clock()
        while self.arrivals and self.arrivals[0] <= now - WINDOW:
            self.arrivals.popleft()
        if len(self.arrivals) >= self.per_minute:
            # The oldest request leaves the window first, and only then is there room.
            wait = max(1, math.ceil(self.arrivals[0] + WINDOW - now))
            raise Refused("rate", f"{self.per_minute} requests per minute allowed", wait)
        if self.active >= self.max_active:
            raise Refused("active", f"{self.max_active} requests are already active", 2)
        self.arrivals.append(now)
        self.active += 1

    def leave(self):
        self.active -= 1
