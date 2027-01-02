"""The same router behind the OpenAI chat API, for clients that already speak it.

The route and the reason are in the response's `router` field. Each question is independent, so a
conversation is refused: dropping its earlier turns would answer a question nobody asked."""

import json
import time
from contextlib import aclosing
from typing import Literal

from fastapi.responses import JSONResponse
from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from .models import ChatRequest, OutputTokens

MODEL = "jev-router"


class TextPart(BaseModel):
    type: Literal["text"]
    text: str


class Message(BaseModel):
    role: Literal["system", "developer", "user", "assistant", "tool"]
    # A string, or a list of parts as newer clients send it; only text parts can be routed.
    content: str | list[TextPart]

    @field_validator("content", mode="wrap")
    @classmethod
    def only_text(cls, content, validate):
        """One error for the field: a union has one for each of its types, and the first is for the
        string, also when the caller sent a list."""
        try:
            return validate(content)
        except ValidationError:
            raise PydanticCustomError(
                "not_text", "Input should be text or a list of text parts"
            ) from None

    @property
    def text(self):
        if isinstance(self.content, str):
            return self.content
        return "\n".join(part.text for part in self.content)


class StreamOptions(BaseModel):
    include_usage: bool | None = None


class CompletionRequest(BaseModel):
    # Other OpenAI parameters are accepted and have no effect; the router sets its own.
    model_config = ConfigDict(extra="ignore")
    model: Literal["jev-router"]
    messages: list[Message] = Field(min_length=1)
    # Its range is checked here, where the error names the one of the two that was sent.
    max_tokens: OutputTokens = Field(
        default=ChatRequest.model_fields["max_tokens"].default,
        validation_alias=AliasChoices("max_tokens", "max_completion_tokens"),
    )
    stream: bool = False
    stream_options: StreamOptions | None = None
    # One answer per question: asking for more and getting one would go unnoticed.
    n: Literal[1] | None = None

    @model_validator(mode="before")
    @classmethod
    def unset_when_null(cls, body):
        """Clients send `"max_tokens": null` to set no limit of their own, and `"stream": null`
        for no stream: in OpenAI's API a null parameter is one that was not sent. So the default
        applies, and a null `max_tokens` does not hide a `max_completion_tokens` beside it."""
        if isinstance(body, dict):
            return {name: value for name, value in body.items() if value is not None}
        return body

    @model_validator(mode="after")
    def one_question(self):
        if [m.role for m in self.messages] != ["user"]:
            raise ValueError("Send one user message: this router keeps no conversation")
        try:
            self.question  # noqa: B018 - the limits of the question are checked here
        except ValidationError as invalid:
            # The caller sent no `question`: name the field they did send.
            raise PydanticCustomError(
                "invalid_question",
                "messages.0.content: {message}",
                {"message": invalid.errors()[0]["msg"]},
            ) from None
        return self

    @property
    def question(self):
        return ChatRequest(question=self.messages[0].text, max_tokens=self.max_tokens)

    @property
    def with_usage(self):
        return bool(self.stream_options and self.stream_options.include_usage)


def error(status, message, headers=None):
    kind = "invalid_request_error" if status < 500 and status != 429 else "router_error"
    body = {"error": {"message": message, "type": kind, "param": None, "code": None}}
    return JSONResponse(body, status, headers=headers)


def usage(reported):
    prompt, completion = reported["prompt_tokens"] or 0, reported["completion_tokens"] or 0
    total = prompt + completion
    return {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": total}


def finish(result):
    return "length" if result["truncated"] else "stop"


def routing(plan):
    """What the router decided, without the text of its sources."""
    keys = ("route", "policy_reason", "decision", "estimated_jev_cost_usd", "generation_model")
    return {k: plan[k] for k in keys} | {"sources": [s["id"] for s in plan["sources"]]}


def envelope(kind, request_id):
    return {
        "id": f"chatcmpl-{request_id}",
        "object": kind,
        "created": int(time.time()),
        "model": MODEL,
    }


def completion(result, request_id):
    message = {"role": "assistant", "content": result["answer"]}
    choice = {"index": 0, "message": message, "finish_reason": finish(result)}
    return envelope("chat.completion", request_id) | {
        "choices": [choice],
        "usage": usage(result["usage"]),
        "router": routing(result) | {"timing": result["timing"]},
    }


async def chunks(events, request_id, with_usage):
    """The router's events as server-sent chat.completion.chunk objects."""
    head = envelope("chat.completion.chunk", request_id)

    def chunk(delta, finish_reason=None, **more):
        choices = [{"index": 0, "delta": delta, "finish_reason": finish_reason}]
        return sse(head | {"choices": choices} | more)

    def sse(data):
        return f"data: {json.dumps(data)}\n\n"

    async with aclosing(events):
        async for event in events:
            if event["type"] == "decision":
                yield chunk({"role": "assistant", "content": ""}, router=routing(event))
            elif event["type"] == "text":
                yield chunk({"content": event["text"]})
            elif event["type"] == "error":
                # No finish_reason and no [DONE]: the answer did not finish.
                yield sse({"error": {"message": event["detail"], "type": "router_error"}})
            else:
                yield chunk({}, finish(event))
                if with_usage:
                    yield sse(head | {"choices": [], "usage": usage(event["usage"])})
                yield "data: [DONE]\n\n"
