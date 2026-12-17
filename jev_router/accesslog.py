"""One JSON line for each request: its route, outcome and timing, never its text or its key."""

import json
import logging
import re
import secrets
import sys
import time

from starlette.datastructures import Headers, MutableHeaders

log = logging.getLogger("jev_router.access")
# Probes and scrapes come every few seconds and say nothing when they succeed.
QUIET = {"/healthz", "/readyz", "/metrics"}
ID = re.compile(r"[A-Za-z0-9._-]{1,64}")


def configure():
    if log.level == logging.NOTSET:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)
        log.propagate = False


class AccessLog:
    """Gives each request an ID, the caller's X-Request-ID when it is a plain one, and logs it.

    Handlers find it in `request.state.request_id` and add fields to `request.state.log`."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        given = Headers(scope=scope).get("x-request-id", "")
        request_id = given if ID.fullmatch(given) else secrets.token_hex(8)
        fields = {}
        scope.setdefault("state", {}).update(log=fields, request_id=request_id)
        started, status = time.perf_counter(), None

        async def with_id(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, with_id)
        finally:
            if scope["path"] not in QUIET or status != 200:
                line = {
                    "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "request_id": request_id,
                    "method": scope["method"],
                    "path": scope["path"],
                    "status": status,
                    "ms": round((time.perf_counter() - started) * 1000, 1),
                }
                log.info(json.dumps(line | fields))
