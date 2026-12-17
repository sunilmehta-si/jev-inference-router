import asyncio
import secrets
import time
from contextlib import asynccontextmanager
from importlib.resources import files

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response

from . import __version__
from .config import Settings
from .decision import DecisionUnavailable, DemoDecider, JevDecider, effective_route
from .generation import DemoGenerator, GenerationUnavailable, LocalGenerator
from .limits import Limits, Refused
from .metrics import Metrics
from .models import ChatRequest
from .pricing import cost_usd
from .retrieval import Knowledge
from .web import BodyLimit, SecurityHeaders, docs_page

CLARIFY = (
    "Please provide the specific service, goal, error message, and relevant context. "
    "This application can explain and recommend steps; it does not execute infrastructure changes."
)


def configuration_answer(question, settings):
    text = question.lower().rstrip("?. ")
    if text in {
        "what is the router output token limit",
        "what is this router's output token limit",
    }:
        return "This router accepts a maximum of 512 output tokens per request."
    if text in {"what port does this router use", "where is this router's ui"}:
        return "The default local UI is http://127.0.0.1:8100/."
    if text in {"what mode is this router running in", "what is the router mode"}:
        return f"This router is running in {settings.mode} mode."
    return None


def create_app(settings=None, decider=None, generator=None):
    settings = settings or Settings.from_env()
    decider = decider or (JevDecider(settings) if settings.mode == "live" else DemoDecider())
    generator = generator or (
        LocalGenerator(settings) if settings.mode == "live" else DemoGenerator()
    )
    knowledge = Knowledge()
    metrics = Metrics()
    limits = Limits(settings.requests_per_minute, settings.max_active)

    @asynccontextmanager
    async def lifespan(app):
        yield
        await decider.close()
        await generator.close()

    app = FastAPI(
        title="Jev Inference Router",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )
    app.add_middleware(BodyLimit, rejected=metrics.rejected)
    app.add_middleware(SecurityHeaders)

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

    @app.get("/api/config")
    async def config():
        return {
            "mode": settings.mode,
            "auth_required": bool(settings.router_key),
            "jev_model": settings.typesafe_model,
            "llm_model": settings.llm_model,
            "confidence_min": settings.confidence_min,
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
    async def chat(payload: ChatRequest):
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
                answer = configuration_answer(payload.question, settings)
                if answer:
                    route, outcome = "configuration", "ok"
                    return {
                        "mode": settings.mode,
                        "route": route,
                        "policy_reason": "deterministic_allowlist",
                        "decision": None,
                        "sources": [],
                        "answer": answer,
                        "timing": {"decision_ms": 0, "generation_ms": 0, "total_ms": 0},
                        "estimated_jev_cost_usd": 0,
                        "generation_model": None,
                    }
                documents = knowledge.search(payload.question)
                try:
                    decision = await decider.decide(payload.question, documents)
                except DecisionUnavailable:
                    outcome = "decision_unavailable"
                    return {
                        "mode": settings.mode,
                        "route": "clarify",
                        "decision": None,
                        "policy_reason": outcome,
                        "sources": [],
                        "answer": "Jev is unavailable. Retry later; no decision was accepted.",
                        "timing": {"total_ms": round((time.perf_counter() - start) * 1000, 2)},
                        "estimated_jev_cost_usd": None,
                        "generation_model": None,
                    }
                metrics.decision_latency.observe(decision.duration_ms / 1000)
                if decision.source == "jev":
                    metrics.input_tokens.inc(decision.input_tokens or 0)
                route, reason, relevant = effective_route(
                    decision, documents, settings.confidence_min
                )
                generated_at = time.perf_counter()
                if route == "clarify":
                    answer = CLARIFY
                else:
                    answer = await generator.answer(payload.question, relevant, payload.max_tokens)
                outcome = "ok"
                return {
                    "mode": settings.mode,
                    "route": route,
                    "policy_reason": reason,
                    "decision": decision.model_dump(),
                    "sources": [
                        {"id": d["id"], "text": d["text"], "relevance": decision.relevance[d["id"]]}
                        for d in relevant
                    ],
                    "answer": answer,
                    "timing": {
                        "decision_ms": round(decision.duration_ms, 2),
                        "generation_ms": round((time.perf_counter() - generated_at) * 1000, 2),
                        "total_ms": round((time.perf_counter() - start) * 1000, 2),
                    },
                    "estimated_jev_cost_usd": cost_usd(decision.input_tokens),
                    "generation_model": (
                        settings.llm_model if settings.mode == "live" else "offline-demo"
                    )
                    if route != "clarify"
                    else None,
                }
        except GenerationUnavailable:
            outcome = "generation_unavailable"
            raise HTTPException(
                503, "Local Qwen gateway unavailable. Check port 8000 and LLM_API_KEY."
            ) from None
        except TimeoutError:
            outcome = "timeout"
            raise HTTPException(504, "Request exceeded its time budget") from None
        finally:
            limits.leave()
            metrics.requests.labels(route, outcome).inc()
            metrics.latency.observe(time.perf_counter() - start)

    return app
