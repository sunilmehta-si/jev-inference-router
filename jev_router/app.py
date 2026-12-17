import asyncio
import secrets
import time
from contextlib import asynccontextmanager
from importlib.resources import files

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response

from . import __version__, accesslog
from .config import Settings
from .decision import DemoDecider, JevDecider
from .generation import DemoGenerator, GenerationUnavailable, LocalGenerator
from .guards import guarded
from .limits import Limits, Refused
from .metrics import Metrics
from .models import ChatRequest
from .pipeline import Pipeline
from .web import BodyLimit, ClientGone, SecurityHeaders, docs_page, while_connected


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
    app.add_middleware(SecurityHeaders)
    accesslog.configure()
    app.add_middleware(accesslog.AccessLog)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        metrics.rejected.labels("invalid").inc()
        return await request_validation_exception_handler(request, exc)

    def authenticate(request: Request):
        if settings.router_key:
            expected = "Bearer " + settings.router_key
            actual = request.headers.get("authorization", "")
            if not secrets.compare_digest(actual.encode(), expected.encode()):
                metrics.rejected.labels("auth").inc()
                raise HTTPException(401, "Invalid router API key")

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
            "max_output_tokens": 512,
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

    @app.post("/api/chat", dependencies=[Depends(authenticate)])
    async def chat(payload: ChatRequest, request: Request):
        try:
            limits.enter()
        except Refused as refused:
            metrics.rejected.labels(refused.reason).inc()
            raise HTTPException(
                429, refused.message, headers={"Retry-After": str(refused.retry_after)}
            ) from None
        start = time.perf_counter()
        route, outcome = "clarify", "error"
        try:
            async with asyncio.timeout(settings.request_timeout):
                plan = await while_connected(request, pipeline.plan(payload.question))
                route = plan.route
                request.state.log |= plan.log_fields()
                result = await while_connected(request, pipeline.answer(plan, payload, start))
                outcome = plan.outcome
                return result
        except GenerationUnavailable as failure:
            outcome = "generation_unavailable"
            wait = {"Retry-After": failure.retry_after} if failure.retry_after else None
            raise HTTPException(503, failure.message, headers=wait) from None
        except ClientGone:
            outcome = "client_gone"
            return Response(status_code=499)  # Nobody reads it; the code is for the server's log.
        except TimeoutError:
            outcome = "timeout"
            raise HTTPException(504, "Request exceeded its time budget") from None
        finally:
            limits.leave()
            request.state.log["outcome"] = outcome
            metrics.requests.labels(route, outcome).inc()
            metrics.latency.observe(time.perf_counter() - start)

    return app
