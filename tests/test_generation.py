import json

import httpx
import pytest

from jev_router.app import create_app
from jev_router.config import Settings
from jev_router.decision import DemoDecider
from jev_router.generation import Generation, GenerationUnavailable, LocalGenerator


def generator(handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return LocalGenerator(Settings(llm_key="llm-key"), client)


def completion(text="An answer.", finish="stop", **body):
    choice = {"message": {"role": "assistant", "content": text}, "finish_reason": finish}
    return httpx.Response(200, json={"choices": [choice]} | body)


def refused(request):
    raise httpx.ConnectError("secret-host")


def stalled(request):
    raise httpx.ReadTimeout("slow")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("handler", "reason"),
    [
        (lambda r: httpx.Response(401, text="secret"), "auth"),
        (lambda r: httpx.Response(429, headers={"Retry-After": "7"}), "overloaded"),
        (lambda r: httpx.Response(503), "overloaded"),
        (lambda r: httpx.Response(404, text="secret model path"), "rejected"),
        (lambda r: httpx.Response(500), "upstream_error"),
        (lambda r: httpx.Response(408), "timeout"),
        (lambda r: httpx.Response(504, text="<html>secret gateway</html>"), "timeout"),
        (lambda r: httpx.Response(200, text="<html>secret</html>"), "invalid_response"),
        (lambda r: httpx.Response(200, json={"choices": []}), "invalid_response"),
        (lambda r: completion(text="  "), "invalid_response"),
        (refused, "unreachable"),
        (stalled, "timeout"),
    ],
)
async def test_every_failure_has_a_reason_and_a_message_without_details(handler, reason):
    app = create_app(Settings(), DemoDecider(), generator(handler))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://test"
    ) as client:
        response = await client.post("/api/chat", json={"question": "Explain Linux"})
        metrics = (await client.get("/metrics")).text
    assert response.status_code == 503
    assert response.json() == {"detail": GenerationUnavailable.MESSAGES[reason]}
    assert "secret" not in response.text
    assert f'router_generation_failures_total{{reason="{reason}"}} 1.0' in metrics


@pytest.mark.asyncio
async def test_a_busy_gateway_passes_its_retry_after_on():
    busy = generator(lambda r: httpx.Response(429, headers={"Retry-After": "7"}))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(create_app(Settings(), DemoDecider(), busy)),
        base_url="http://test",
    ) as client:
        response = await client.post("/api/chat", json={"question": "Explain Linux"})
    assert response.headers["Retry-After"] == "7"


@pytest.mark.asyncio
async def test_an_answer_cut_off_at_the_limit_says_so_and_its_tokens_are_counted():
    usage = {"prompt_tokens": 40, "completion_tokens": 16}
    cut = generator(lambda r: completion("Readiness probes are", "length", usage=usage))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(create_app(Settings(), DemoDecider(), cut)),
        base_url="http://test",
    ) as client:
        answer = {"question": "Explain Linux", "max_tokens": 16}
        body = (await client.post("/api/chat", json=answer)).json()
        metrics = (await client.get("/metrics")).text
    assert body["truncated"] is True and body["usage"] == usage
    assert 'router_llm_tokens_total{kind="completion"} 16.0' in metrics
    assert "router_truncated_answers_total 1.0" in metrics


def sse(*events):
    return "".join(f"data: {e if isinstance(e, str) else json.dumps(e)}\n\n" for e in events)


def delta(text=None, finish=None):
    return {"choices": [{"delta": {"content": text} if text else {}, "finish_reason": finish}]}


USAGE = {"choices": [], "usage": {"prompt_tokens": 40, "completion_tokens": 3}}


async def collect(answers):
    pieces, last = [], None
    async for item in answers:
        if isinstance(item, str):
            pieces.append(item)
        else:
            last = item
    return pieces, last


@pytest.mark.asyncio
async def test_a_streamed_answer_arrives_in_pieces_then_whole_with_its_tokens():
    asked = []

    def gateway(request):
        asked.append(json.loads(request.content))
        body = sse(delta(), delta("Linux "), delta("is."), delta(finish="length"), USAGE, "[DONE]")
        return httpx.Response(200, text=": keep-alive\n\n" + body)

    pieces, whole = await collect(generator(gateway).stream("Explain Linux", [], 64))
    assert pieces == ["Linux ", "is."]
    assert whole == Generation("Linux is.", 40, 3, truncated=True)
    assert asked[0]["stream"] is True and asked[0]["stream_options"] == {"include_usage": True}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (httpx.Response(429, text="secret"), "overloaded"),
        (httpx.Response(200, text=sse(delta("Half an ans"))), "invalid_response"),
        (httpx.Response(200, text=sse("[DONE]")), "invalid_response"),
        (httpx.Response(200, text=sse(delta("a"), "{broken")), "invalid_response"),
        # vLLM's error event, then its [DONE]: the model failed, whatever the code says.
        (
            httpx.Response(
                200, text=sse(delta("a"), {"error": {"message": "secret", "code": 400}}, "[DONE]")
            ),
            "upstream_error",
        ),
        (httpx.Response(200, text=sse({"error": "secret"})), "upstream_error"),
    ],
)
async def test_a_stream_that_fails_or_stops_early_is_a_failure(response, reason):
    with pytest.raises(GenerationUnavailable) as failed:
        await collect(generator(lambda r: response).stream("Explain Linux", [], 64))
    assert failed.value.reason == reason and "secret" not in failed.value.message


@pytest.mark.parametrize("seconds", [45.0, 120.0])
def test_the_model_may_take_as_long_as_the_request_allows(seconds):
    timeout = LocalGenerator(Settings(request_timeout=seconds)).client.timeout
    assert (timeout.read, timeout.write, timeout.pool) == (seconds, seconds, seconds)
    assert timeout.connect == 5.0


@pytest.mark.asyncio
@pytest.mark.parametrize("end", ["\n", "\r\n"])
async def test_a_streamed_answer_may_hold_any_character_that_json_allows(end):
    """The client's line reader also breaks at U+2028, U+2029 and U+0085, which vLLM writes as
    they are: the event was cut in two, and the answer was one that could not be read."""
    text = "one\u2028two\u2029three\u0085four café"
    events = [json.dumps(delta(text), ensure_ascii=False), json.dumps(delta(finish="stop"))]
    # No line end after the last event, and pieces from the network that end inside a character.
    raw = f"{end}{end}".join(f"data: {event}" for event in events).encode()

    async def network():
        for at in range(0, len(raw), 7):
            yield raw[at : at + 7]

    gateway = generator(lambda r: httpx.Response(200, content=network()))
    pieces, whole = await collect(gateway.stream("Explain Linux", [], 64))
    assert pieces == [text] and whole.text == text


@pytest.mark.asyncio
async def test_a_redirect_is_the_same_failure_streamed_or_not():
    """A gateway behind http:// that sends everyone to https:// was "an answer that could not be
    read" in a stream, and a refused request in a whole answer and in /readyz."""
    moved = httpx.Response(307, headers={"Location": "https://gateway/v1/chat/completions"})
    gateway, reasons = generator(lambda r: moved), []
    for asked in (
        gateway.answer("Explain Linux", [], 64),
        collect(gateway.stream("Explain Linux", [], 64)),
        gateway.check(),
    ):
        with pytest.raises(GenerationUnavailable) as failed:
            await asked
        reasons.append(failed.value.reason)
    assert reasons == ["rejected"] * 3


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "usage",
    [
        [40, 3],
        "none",
        {"prompt_tokens": "40", "completion_tokens": 3.5},
        {"prompt_tokens": -1, "completion_tokens": True},
    ],
)
async def test_an_answer_whose_token_usage_cannot_be_read_is_still_an_answer(usage):
    """It was a 500, or a stream cut off after its last word: a missing usage is fine, and one
    that makes no sense says no less."""

    def gateway(request):
        if not json.loads(request.content)["stream"]:
            return completion("Linux.", usage=usage)
        body = sse(delta("Linux.", "stop"), {"choices": [], "usage": usage}, "[DONE]")
        return httpx.Response(200, text=body)

    unknown = {"prompt_tokens": None, "completion_tokens": None}
    for path in ("/api/chat", "/api/chat/stream"):
        app = create_app(Settings(), DemoDecider(), generator(gateway))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app), base_url="http://test"
        ) as client:
            response = await client.post(path, json={"question": "Explain Linux"})
        assert response.status_code == 200
        assert json.loads(response.text.splitlines()[-1])["usage"] == unknown


@pytest.mark.asyncio
async def test_a_chunk_whose_error_is_null_reports_no_error():
    """Some gateways put every field into each chunk: the first one ended the answer."""
    chunks = [{"error": None} | c for c in (delta("Linux "), delta("is.", "stop"), USAGE)]
    gateway = generator(lambda r: httpx.Response(200, text=sse(*chunks, "[DONE]")))
    pieces, whole = await collect(gateway.stream("Explain Linux", [], 64))
    assert pieces == ["Linux ", "is."] and whole == Generation("Linux is.", 40, 3)


@pytest.mark.asyncio
async def test_a_whole_answer_with_half_a_surrogate_pair_is_still_an_answer():
    """A gateway that cuts a JSON string between the two halves of an emoji sends one of them. It
    has no UTF-8, so writing the answer was a 500, with the outcome "ok" in the metrics."""
    half = '{"choices": [{"message": {"content": "Linux \\ud83d is \\ud83d\\ude00."}}]}'
    app = create_app(Settings(), DemoDecider(), generator(lambda r: httpx.Response(200, text=half)))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app, raise_app_exceptions=False), base_url="http://test"
    ) as client:
        response = await client.post("/api/chat", json={"question": "Explain Linux"})
    assert response.status_code == 200
    assert response.json()["answer"] == "Linux \ufffd is \U0001f600."


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [{"message": "secret", "code": 400}, "secret"])
async def test_an_error_sent_with_200_is_the_same_failure_streamed_or_not(error):
    """The same gateway and the same failure: `upstream_error` in a stream, and in a whole answer
    "an answer that could not be read"."""
    gateway, reasons = generator(lambda r: httpx.Response(200, json={"error": error})), []
    stream = generator(lambda r: httpx.Response(200, text=sse({"error": error}, "[DONE]")))
    for asked in (
        gateway.answer("Explain Linux", [], 64),
        collect(stream.stream("Explain Linux", [], 64)),
    ):
        with pytest.raises(GenerationUnavailable) as failed:
            await asked
        reasons.append(failed.value.reason)
    assert reasons == ["upstream_error"] * 2


@pytest.mark.asyncio
async def test_a_whole_answer_whose_error_is_null_is_an_answer():
    gateway = generator(lambda r: completion("Linux.", error=None))
    assert (await gateway.answer("Explain Linux", [], 64)).text == "Linux."


@pytest.mark.asyncio
@pytest.mark.parametrize("choices", [{"choices": None}, {}])
async def test_a_chunk_without_choices_does_not_end_the_answer(choices):
    """A gateway in Go writes an empty list as null, in the chunk with the usage: the answer was
    complete, and the caller got an error after its last word."""
    last = choices | {"usage": USAGE["usage"]}
    body = sse(delta("Linux "), delta("is.", "stop"), last, "[DONE]")
    gateway = generator(lambda r: httpx.Response(200, text=body))
    pieces, whole = await collect(gateway.stream("Explain Linux", [], 64))
    assert pieces == ["Linux ", "is."] and whole == Generation("Linux is.", 40, 3)


@pytest.mark.asyncio
async def test_a_stream_of_chunks_without_choices_is_no_answer():
    gateway = generator(lambda r: httpx.Response(200, text=sse({"choices": None}, "[DONE]")))
    with pytest.raises(GenerationUnavailable) as failed:
        await collect(gateway.stream("Explain Linux", [], 64))
    assert failed.value.reason == "invalid_response"
