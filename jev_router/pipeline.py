"""From a question to an answer: the fixed answers, the decision, the policy, the generation."""

import asyncio
import time
from contextlib import aclosing
from dataclasses import dataclass, field

from .decision import DecisionUnavailable, plain, rule_route
from .generation import Generation, GenerationUnavailable
from .models import MAX_OUTPUT_TOKENS
from .policy import Policy
from .pricing import cost_usd
from .retrieval import Knowledge

CLARIFY = (
    "Please provide the specific service, goal, error message, and relevant context. "
    "This application can explain and recommend steps; it does not execute infrastructure changes."
)

# What to ask for depends on why there was no answer; any other reason asks for context.
CLARIFICATIONS = {
    "low_confidence": (
        "It is not clear what kind of question this is. Say whether you want a general "
        "explanation or something about this router, and add the detail that decides it."
    ),
    "no_relevant_document": (
        "This reads as a question about this router, but none of its documents answer it. "
        "Name the setting, limit, or behavior you mean."
    ),
}


def configuration_answer(question, settings):
    # Spaces and line breaks between the words do not make it another question, or a paid one;
    # neither does the apostrophe a phone types.
    text = plain(question).rstrip("?. ")
    if text in {
        "what is the router output token limit",
        "what is this router's output token limit",
    }:
        return f"This router accepts a maximum of {MAX_OUTPUT_TOKENS} output tokens per request."
    if text in {"what port does this router use", "where is this router's ui"}:
        return f"The local UI is http://127.0.0.1:{settings.port}/."
    if text in {"what mode is this router running in", "what is the router mode"}:
        return f"This router is running in {settings.mode} mode."
    return None


@dataclass
class Plan:
    """How a question will be answered: with the fixed `text`, or by the generator when None."""

    route: str
    reason: str
    outcome: str = "ok"
    text: str | None = None
    decision: object = None
    documents: list = field(default_factory=list)
    decision_ms: float = 0
    # Why Jev gave no decision, when it was needed and there is none.
    failure: str | None = None

    def log_fields(self):
        fields = {"route": self.route, "reason": self.reason, "decision_ms": self.decision_ms}
        if self.decision:
            fields |= {"confidence": self.decision.confidence, "cached": self.decision.cached}
        if self.failure:
            fields["jev_failure"] = self.failure
        return fields


class Pipeline:
    def __init__(self, settings, decider, generator, metrics):
        self.settings, self.metrics = settings, metrics
        self.decider, self.generator = decider, generator
        self.knowledge = Knowledge()
        self.policy = Policy.of(settings)
        self.checking, self.check_again_at, self.model_state = asyncio.Lock(), 0.0, "unknown"

    async def close(self):
        await self.decider.close()
        await self.generator.close()

    async def readiness(self):
        """(ready, details). Ready means the local model can be asked. Jev is not asked, since
        every call to it is paid; what its last calls showed is reported beside it."""
        async with self.checking:
            if time.monotonic() >= self.check_again_at:
                try:
                    await self.generator.check()
                    self.model_state = "ok"
                except GenerationUnavailable as failure:
                    self.model_state = failure.reason
                self.check_again_at = time.monotonic() + 5
        jev = "paused" if self.metrics.jev_paused else "ok"
        return self.model_state == "ok", {"model": self.model_state, "jev": jev}

    async def plan(self, question):
        answer = configuration_answer(question, self.settings)
        if answer:
            return Plan("configuration", "deterministic_allowlist", text=answer)
        documents = self.knowledge.search(question)
        started = time.perf_counter()
        try:
            decision = await self.decider.decide(question, documents)
        except DecisionUnavailable as failure:
            self.metrics.decision_failures.labels(failure.reason).inc()
            plan = self.without_decision(question, documents)
            if failure.reason == "budget" and plan.outcome == "decision_unavailable":
                plan.text = "Today's budget for Jev is used up. It starts again at 00:00 UTC."
            plan.decision_ms, plan.failure = elapsed_ms(started), failure.reason
            return plan
        if not decision.cached:
            self.metrics.decision_latency.observe(decision.duration_ms / 1000)
        if decision.source == "jev":
            self.metrics.input_tokens.inc(decision.input_tokens or 0)
        route, reason, relevant = self.policy.apply(decision, documents)
        if decision.source == "jev":
            agree = "yes" if rule_route(question) == route else "no"
            self.metrics.rules_agree.labels(agree).inc()
        text = CLARIFICATIONS.get(reason, CLARIFY) if route == "clarify" else None
        return Plan(
            route,
            reason,
            text=text,
            decision=decision,
            documents=relevant,
            decision_ms=round(decision.duration_ms, 2),
        )

    def without_decision(self, question, documents):
        """Jev gave no decision: say so, or route by the keyword rules when the settings allow it.

        The rules have no probabilities, so none are shown, and the reason names them."""
        if self.settings.fallback == "clarify":
            return Plan(
                "clarify",
                "decision_unavailable",
                outcome="decision_unavailable",
                text="Jev is unavailable. Retry later; no decision was accepted.",
            )
        route = rule_route(question)
        if route == "retrieve" and not documents:
            route = "clarify"
        return Plan(
            route,
            "fallback_rules",
            outcome="fallback",
            text=CLARIFY if route == "clarify" else None,
            documents=documents if route == "retrieve" else [],
        )

    def describe(self, plan):
        """What is known once the question has a plan: everything but the generated answer."""
        decision = plan.decision
        generated_by = self.settings.llm_model if self.settings.mode == "live" else "offline-demo"
        return {
            "mode": self.settings.mode,
            "route": plan.route,
            "policy_reason": plan.reason,
            "decision": decision.model_dump() if decision else None,
            "sources": [
                {
                    "id": d["id"],
                    "text": d["text"],
                    "relevance": decision.relevance[d["id"]] if decision else None,
                }
                for d in plan.documents
            ],
            "estimated_jev_cost_usd": self.cost(plan),
            "generation_model": generated_by if plan.text is None else None,
        }

    def cost(self, plan):
        if plan.decision:
            return cost_usd(plan.decision.input_tokens)
        # No call was made, Jev turned it away, or it failed and may still have been billed.
        return 0 if plan.failure in (None, *DecisionUnavailable.UNBILLED) else None

    async def generate(self, payload, plan):
        try:
            generation = await self.generator.answer(
                payload.question, plan.documents, payload.max_tokens
            )
        except GenerationUnavailable as failure:
            self.metrics.generation_failures.labels(failure.reason).inc()
            raise
        self.metrics.count_tokens(generation)
        return generation

    async def answer(self, plan, payload, started):
        generating = time.perf_counter()
        generation = Generation(plan.text)
        if plan.text is None:
            generation = await self.generate(payload, plan)
        result = self.result(plan, generation, generating, started)
        return self.describe(plan) | {"answer": generation.text} | result

    async def stream(self, plan, payload, started):
        """Events of type `text`, then one of type `done`."""
        generating, first = time.perf_counter(), None
        generation = Generation(plan.text)
        if plan.text is not None:
            yield {"type": "text", "text": plan.text}
        else:
            pieces = self.generator.stream(payload.question, plan.documents, payload.max_tokens)
            try:
                async with aclosing(pieces):
                    async for piece in pieces:
                        if isinstance(piece, Generation):
                            generation = piece
                            continue
                        if first is None:
                            first = elapsed_ms(started)
                            self.metrics.first_text.observe(first / 1000)
                        yield {"type": "text", "text": piece}
            except GenerationUnavailable as failure:
                self.metrics.generation_failures.labels(failure.reason).inc()
                raise
            self.metrics.count_tokens(generation)
        result = self.result(plan, generation, generating, started)
        result["timing"]["first_text_ms"] = first
        yield {"type": "done"} | result

    def result(self, plan, generation, generating, started):
        return {
            "truncated": generation.truncated,
            "usage": {
                "prompt_tokens": generation.prompt_tokens,
                "completion_tokens": generation.completion_tokens,
            },
            "timing": {
                "decision_ms": plan.decision_ms,
                "generation_ms": elapsed_ms(generating),
                "total_ms": elapsed_ms(started),
            },
        }


def elapsed_ms(started):
    return round((time.perf_counter() - started) * 1000, 2)
