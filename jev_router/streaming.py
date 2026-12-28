"""The streamed answer: the decision as soon as there is one, then the text as it is written."""

import asyncio
import json
from contextlib import aclosing

from fastapi.responses import StreamingResponse

from .generation import GenerationUnavailable

TOO_SLOW = "Request exceeded its time budget"


class ReaderTooSlow(TimeoutError):
    """The time ran out while a piece was out with the reader, not while the model wrote."""


async def until(deadline, items):
    """The items, each awaited no later than the deadline. No timeout is open while one is out
    with the reader, since its cancellation would then land in the reader's code."""
    async with aclosing(items):
        while True:
            late = asyncio.get_running_loop().time() >= deadline
            try:
                async with asyncio.timeout_at(deadline):
                    try:
                        item = await anext(items)
                    except StopAsyncIteration:
                        return
            except TimeoutError:
                raise ReaderTooSlow if late else TimeoutError from None
            yield item


async def events(turn, pipeline, payload, seconds):
    """Dictionaries to send, the last of type `done` or `error`."""
    deadline = asyncio.get_running_loop().time() + seconds
    try:
        async with asyncio.timeout_at(deadline):
            plan = await pipeline.plan(payload.question)
        turn.planned(plan)
        yield {"type": "decision", "decision_ms": plan.decision_ms} | pipeline.describe(plan)
        async with aclosing(until(deadline, pipeline.stream(plan, payload, turn.started))) as rest:
            async for event in rest:
                if event["type"] == "done":
                    turn.outcome = plan.outcome
                yield event
    except GenerationUnavailable as failure:
        turn.outcome = "generation_unavailable"
        yield {"type": "error", "status": 503, "detail": failure.message}
    except TimeoutError as slow:
        turn.timed_out(waited=not isinstance(slow, ReaderTooSlow))
        yield {"type": "error", "status": 504, "detail": TOO_SLOW}


async def json_lines(items):
    async with aclosing(items):
        async for item in items:
            yield json.dumps(item) + "\n"


class TurnResponse(StreamingResponse):
    """Ends the turn when the response is over: sent, failed, or left by the client, and also
    when the client was gone before the first piece, which is before any generator has run."""

    def __init__(self, turn, body, media_type):
        super().__init__(body, media_type=media_type, headers={"X-Accel-Buffering": "no"})
        self.turn, self.body = turn, body

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
            self.turn.outcome = self.turn.outcome or "client_gone"
        except asyncio.CancelledError:
            self.turn.outcome = self.turn.outcome or "client_gone"
            raise
        finally:
            await self.body.aclose()
            self.turn.end()
