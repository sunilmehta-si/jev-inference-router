"""What every request passes before and after the application: body size and headers."""

import asyncio
import base64
import hashlib
import re

from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers, MutableHeaders

from . import openai_api

CONTENT_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self'; "
    "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'"
)

SWAGGER_CDN = "https://cdn.jsdelivr.net"


def docs_page(title):
    """The API documentation, with a policy that lets it load Swagger UI and run its own script.

    The page's one inline script is allowed by its hash, so no other inline script runs.
    """
    page = get_swagger_ui_html(
        openapi_url="/openapi.json",
        title=title,
        swagger_favicon_url="data:,",
        oauth2_redirect_url=None,
    )
    inline = re.findall(rb"<script>(.*?)</script>", page.body, re.S)
    hashes = " ".join(
        f"'sha256-{base64.b64encode(hashlib.sha256(script).digest()).decode()}'"
        for script in inline
    )
    page.headers["Content-Security-Policy"] = CONTENT_POLICY.replace(
        "script-src 'self'", f"script-src 'self' {SWAGGER_CDN} {hashes}"
    ).replace("style-src 'self'", f"style-src 'self' {SWAGGER_CDN} 'unsafe-inline'")
    return page


def refusal(scope, status, detail, headers=None):
    """An error for a caller that no route has answered, in the shape of the API it called."""
    if scope["path"].startswith("/v1/"):
        # An OpenAI client reads the reason from `error`, as for every other refusal there.
        return openai_api.error(status, detail, headers)
    return JSONResponse({"detail": detail}, status, headers=headers)


class BodyLimit:
    """Reads a POST body before the application sees the request: at most `limit` bytes of it,
    and all of it within `timeout` seconds, so a slow sender cannot hold a connection open."""

    def __init__(self, app, rejected, limit=16384, timeout=10):
        self.app, self.rejected, self.limit, self.timeout = app, rejected, limit, timeout

    async def refuse(self, status, detail, scope, receive, send):
        self.rejected.labels("body").inc()
        # The rest of the body is never read, so the connection cannot carry another request.
        close = {"Connection": "close"}
        await refusal(scope, status, detail, close)(scope, receive, send)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        too_big = 413, f"Request body exceeds {self.limit // 1024} KiB"
        declared = Headers(scope=scope).get("content-length", "")
        if declared.isdigit() and int(declared) > self.limit:
            return await self.refuse(*too_big, scope, receive, send)
        chunks, size = [], 0
        try:
            async with asyncio.timeout(self.timeout):
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    size += len(message.get("body", b""))
                    if size > self.limit:
                        return await self.refuse(*too_big, scope, receive, send)
                    chunks.append(message)
                    if not message.get("more_body"):
                        break
        except TimeoutError:
            slow = 408, f"Request body did not arrive within {self.timeout:g} seconds"
            return await self.refuse(*slow, scope, receive, send)

        async def replay():
            if chunks:
                return chunks.pop(0)
            return await receive()

        await self.app(scope, replay, send)


class Unexpected:
    """Answers when the router itself has a mistake. The framework's own 500 is written outside
    every middleware here, so it had no headers, no request ID, and no status in the log. The
    exception goes on to the server, which logs its traceback."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        started = False

        async def watched(message):
            nonlocal started
            started = True
            await send(message)

        try:
            await self.app(scope, receive, watched)
        except Exception:
            if scope["type"] == "http" and not started:
                await refusal(scope, 500, "The router failed to answer")(scope, receive, send)
            raise


class SecurityHeaders:
    """Sets the headers as the response starts, so a streamed body passes through untouched."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "no-store"
                headers["X-Content-Type-Options"] = "nosniff"
                headers.setdefault("Content-Security-Policy", CONTENT_POLICY)
            await send(message)

        await self.app(scope, receive, with_headers)


class ClientGone(Exception):
    """The caller closed the connection, so nobody is waiting for the answer."""


async def while_connected(request, work):
    """Awaits `work`, and cancels it if the client disconnects first."""

    async def disconnected():
        while (await request.receive())["type"] != "http.disconnect":
            pass

    task, gone = asyncio.create_task(work), asyncio.create_task(disconnected())
    try:
        await asyncio.wait({task, gone}, return_when=asyncio.FIRST_COMPLETED)
        if not task.done():
            raise ClientGone
        return task.result()
    finally:
        for each in (task, gone):
            each.cancel()
        # The work's own cleanup is over before the caller's slot is given back.
        await asyncio.gather(task, gone, return_exceptions=True)
