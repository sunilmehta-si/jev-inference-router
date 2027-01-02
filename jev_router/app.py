import asyncio
import secrets
import time
from contextlib import asynccontextmanager
from importlib.resources import files

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__, accesslog, openai_api
from .config import Settings
from .decision import DemoDecider, JevDecider
from .generation import DemoGenerator, GenerationUnavailable, LocalGenerator
from .guards import guarded
from .limits import Limits
from .metrics import Metrics
from .models import (
    MAX_OUTPUT_TOKENS,
    ChatRequest,
    ChatResponse,
    ErrorResponse,
    OpenAIErrorResponse,
)
from .pipeline import Pipeline
from .streaming import TOO_SLOW, TurnResponse, events, json_lines
from .turn import Turn
from .web import BodyLimit, ClientGone, SecurityHeaders, Unexpected, docs_page, while_connected


def create_app(settings=None, decider=None, generator=None):
    settings = settings or Settings.from_env()
    decider = decider or (JevDecider(settings) if settings.mode == "live" else DemoDecider())
    generator = generator or (
        LocalGenerator(settings) if settings.mode == "live" else DemoGenerator()
    )
    metrics = Metrics()
    if settings.mode == "live":
        decider = guarded(decider, metrics, settings)
    pipeline = Pipeline(settings, decider, generator, metrics)
    limits = Limits(settings.requests_per_minute, settings.max_active)

    @asynccontextmanager
    async def lifespan(app):
        yield
        await pipeline.close()

    app = FastAPI(
        title="Jev Inference Router",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )
    app.add_middleware(BodyLimit, rejected=metrics.rejected)
    app.add_middleware(Unexpected)
    app.add_middleware(SecurityHeaders)
    accesslog.configure()
    app.add_middleware(accesslog.AccessLog)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        first = exc.errors()[0]
        not_json = first["type"] == "json_invalid"
        if not_json:
            # FastAPI reads the body as JSON before it asks for the key, so only this mistake
            # arrives here from a caller without one. Every route that takes a body wants the key.
            try:
                authenticate(request)
            except HTTPException as denied:
                return await refused(request, denied)
        metrics.rejected.labels("invalid").inc()
        if request.url.path.startswith("/v1/"):
            if not_json:
                # Its location is a character position, not a field.
                return openai_api.error(400, "The request body is not valid JSON")
            where = ".".join(str(part) for part in first["loc"] if part != "body")
            return openai_api.error(400, f"{where}: {first['msg']}" if where else first["msg"])
        try:
            return await request_validation_exception_handler(request, exc)
        except (ValueError, RecursionError):
            # The answer repeats what was sent, and half a surrogate pair or NaN cannot be
            # written as JSON, nor can lists nested a thousand deep: the same errors then,
            # without the value.
            errors = [{k: v for k, v in e.items() if k != "input"} for e in exc.errors()]
            return JSONResponse({"detail": jsonable_encoder(errors)}, 422)

    # Starlette's own: an unknown path or method under /v1 is answered in OpenAI's shape too.
    @app.exception_handler(StarletteHTTPException)
    async def refused(request, exc):
        if exc.status_code == 400:
            # Only FastAPI raises one, for a body it could not read as JSON for another reason than
            # its syntax, such as Latin-1 text: the same mistake, with the same answer.
            unread = {"type": "json_invalid", "loc": ("body", 0), "msg": "JSON decode error"}
            unread |= {"input": {}, "ctx": {"error": "The body cannot be decoded"}}
            return await invalid(request, RequestValidationError([unread]))
        if request.url.path.startswith("/v1/"):
            return openai_api.error(exc.status_code, exc.detail, exc.headers)
        return await http_exception_handler(request, exc)

    def authenticate(request: Request):
        if settings.router_key:
            # The scheme is case-insensitive (RFC 9110), so `bearer KEY` is the same credential.
            scheme, _, actual = request.headers.get("authorization", "").partition(" ")
            matches = secrets.compare_digest(actual.encode(), settings.router_key.encode())
            if scheme.lower() != "bearer" or not matches:
                metrics.rejected.labels("auth").inc()
                # RFC 9110 asks a 401 to name the scheme it wants.
                raise HTTPException(401, "Invalid router API key", {"WWW-Authenticate": "Bearer"})

    @app.get("/healthz")
    async def health():
        return {"status": "ok", "mode": settings.mode}

    @app.get("/readyz")
    async def ready():
        is_ready, details = await pipeline.readiness()
        status = {"status": "ready" if is_ready else "not ready"} | details
        return JSONResponse(status, 200 if is_ready else 503)

    @app.get("/api/config")
    async def config():
        return {
            "mode": settings.mode,
            "auth_required": bool(settings.router_key),
            "jev_model": settings.typesafe_model,
            "llm_model": settings.llm_model,
            "confidence_min": settings.confidence_min,
            "needs_context_max": settings.needs_context_max,
            "relevance_min": settings.relevance_min,
            "max_output_tokens": MAX_OUTPUT_TOKENS,
        }

    @app.get("/metrics")
    async def prometheus():
        return Response(metrics.render(), media_type="text/plain; version=0.0.4")

    @app.get("/docs", include_in_schema=False)
    async def docs():
        return docs_page("Jev Inference Router")

    @app.get("/")
    async def index():
        path = files("jev_router").joinpath("static/index.html")
        if not path.is_file():
            return JSONResponse(
                {"message": "Backend available; browser UI arrives in milestone 3."}
            )
        return FileResponse(str(path))

    @app.get("/assets/{name}")
    async def asset(name: str):
        if name not in {"app.js", "style.css"}:
            raise HTTPException(404)
        return FileResponse(str(files("jev_router").joinpath("static", name)))

    async def whole_answer(payload, request):
        """The answer as one dictionary, or None when the client left before it was ready."""
        turn = Turn(request, limits, metrics)
        try:
            async with asyncio.timeout(settings.request_timeout):
                plan = await while_connected(request, pipeline.plan(payload.question))
                turn.planned(plan)
                answer = pipeline.answer(plan, payload, turn.started)
                result = await while_connected(request, answer)
                turn.outcome = plan.outcome
                return result
        except GenerationUnavailable as failure:
            turn.outcome = "generation_unavailable"
            wait = {"Retry-After": failure.retry_after} if failure.retry_after else None
            raise HTTPException(503, failure.message, headers=wait) from None
        except ClientGone:
            turn.outcome = "client_gone"
            return None
        except TimeoutError:
            turn.timed_out()
            raise HTTPException(504, TOO_SLOW) from None
        finally:
            turn.end()

    errors = {code: {"model": ErrorResponse} for code in (401, 408, 413, 429, 503, 504)}

    @app.post(
        "/api/chat",
        dependencies=[Depends(authenticate)],
        response_model=ChatResponse,
        responses=errors,
    )
    async def chat(payload: ChatRequest, request: Request):
        return await whole_answer(payload, request) or Response(status_code=499)

    @app.post("/api/chat/stream", dependencies=[Depends(authenticate)])
    async def chat_stream(payload: ChatRequest, request: Request):
        """One JSON object a line: `decision`, then `text` pieces, then `done` or `error`."""
        turn = Turn(request, limits, metrics)
        body = json_lines(events(turn, pipeline, payload, settings.request_timeout))
        return TurnResponse(turn, body, "application/x-ndjson")

    # OpenAI's model object requires `created`; the router's model exists since it started.
    started = int(time.time())

    @app.get("/v1/models", dependencies=[Depends(authenticate)])
    async def models():
        model = {
            "id": openai_api.MODEL,
            "object": "model",
            "created": started,
            "owned_by": "jev-inference-router",
        }
        return {"object": "list", "data": [model]}

    # Described as "4XX", FastAPI adds no 422 of its own, which this API never answers.
    openai_errors = {
        status: {"model": OpenAIErrorResponse, "description": description}
        for status, description in (("4XX", "Refused"), ("5XX", "No answer"))
    }

    @app.post(
        "/v1/chat/completions",
        dependencies=[Depends(authenticate)],
        responses=openai_errors,
    )
    async def chat_completions(payload: openai_api.CompletionRequest, request: Request):
        """The OpenAI chat API, for one user message at a time."""
        request_id = request.state.request_id
        if payload.stream:
            turn = Turn(request, limits, metrics)
            answer = events(turn, pipeline, payload.question, settings.request_timeout)
            body = openai_api.chunks(answer, request_id, payload.with_usage)
            return TurnResponse(turn, body, "text/event-stream")
        result = await whole_answer(payload.question, request)
        return openai_api.completion(result, request_id) if result else Response(status_code=499)

    return app
