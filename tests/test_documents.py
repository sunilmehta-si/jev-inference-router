"""The bundled documents are what the router answers from, so a wrong number in one is a wrong
answer. They state the defaults; these tests hold them to the code."""

import inspect
import re
from pathlib import Path

from jev_router.config import Settings
from jev_router.models import MAX_OUTPUT_TOKENS, MAX_QUESTION, ChatRequest
from jev_router.web import BodyLimit

KNOWLEDGE = Path(__file__).resolve().parents[1] / "jev_router/knowledge"
WORDS = {"four": 4, "thirty": 30}


def document(name):
    return " ".join((KNOWLEDGE / name).read_text().split())


def number(pattern, text):
    found = re.search(pattern, text)
    assert found, pattern
    return WORDS.get(found[1]) or float(found[1])


def test_the_limits_in_the_operations_document():
    text, settings = document("operations.md"), Settings()
    assert number(r"allows (\w+) active requests", text) == settings.max_active
    assert number(r"and (\w+) requests per minute", text) == settings.requests_per_minute
    assert number(r"a (\d+)-second total deadline", text) == settings.request_timeout
    assert number(r"an (\d+)-second Jev decision deadline", text) == settings.decision_timeout
    assert number(r"limited to (\d+) characters", text) == MAX_QUESTION
    assert number(r"body size to (\d+) KiB", text) * 1024 == (
        inspect.signature(BodyLimit).parameters["limit"].default
    )
    assert number(r"output to (\d+) tokens", text) == MAX_OUTPUT_TOKENS


def test_the_thresholds_in_the_routing_document():
    text, settings = document("routing.md"), Settings()
    assert number(r"confidence threshold is (\d\.\d+)", text) == settings.confidence_min
    assert number(r"probability of at least (\d\.\d+)", text) == settings.needs_context_max
    assert number(r"relevance score at least (\d\.\d)", text) == settings.relevance_min


def test_the_request_model_uses_the_same_limits():
    schema = ChatRequest.model_json_schema()["properties"]
    assert schema["max_tokens"]["maximum"] == MAX_OUTPUT_TOKENS
    assert schema["question"]["maxLength"] == MAX_QUESTION
