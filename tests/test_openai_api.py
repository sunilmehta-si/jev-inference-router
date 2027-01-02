import json

import httpx
import pytest

from jev_router.app import create_app
from jev_router.config import Settings
from jev_router.decision import DemoDecider
from jev_router.generation import DemoGenerator, Generation, GenerationUnavailable
from jev_router.models import ChatRequest

KEY = {"Authorization": "Bearer " + "r" * 24}
LIVE = Settings(mode="live", typesafe_key="t" * 24, router_key="r" * 24)


class Answer(DemoGenerator):
    def __init__(self, generation):
        self.generation = generation

    async def answer(self, *args):
        self.asked = args
        if isinstance(self.generation, Exception):
            raise self.generation
        return self.generation


async def complete(generation, headers=KEY, **body):
    app = create_app(LIVE, DemoDecider(), Answer(generation))
    question = {"model": "jev-router", "messages": [{"role": "user", "content": "Explain Linux"}]}
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post("/v1/chat/completions", json=question | body, headers=headers)


@pytest.mark.asyncio
async def test_a_completion_has_the_openai_shape_and_the_route_beside_it():
    response = await complete(Generation("Linux is", 40, 2, truncated=True))
    body = response.json()
    assert body["object"] == "chat.completion" and body["model"] == "jev-router"
    assert body["id"] == "chatcmpl-" + response.headers["x-request-id"]
    assert body["choices"] == [
        {
            "index": 0,
            "message": {"role": "assistant", "content": "Linux is"},
            "finish_reason": "length",
        }
    ]
    assert body["usage"] == {"prompt_tokens": 40, "completion_tokens": 2, "total_tokens": 42}
    assert (body["router"]["route"], body["router"]["sources"]) == ("local_llm", [])


def events(text):
    lines = [line.removeprefix("data: ") for line in text.split("\n\n") if line]
    return [line if line == "[DONE]" else json.loads(line) for line in lines]


@pytest.mark.asyncio
async def test_a_streamed_completion():
    options = {"stream": True, "stream_options": {"include_usage": True}}
    response = await complete(Generation("Linux is.", 40, 2), **options)
    assert response.headers["content-type"].startswith("text/event-stream")
    first, *middle, last, usage, done = events(response.text)
    assert first["choices"][0]["delta"]["role"] == "assistant"
    assert first["router"]["route"] == "local_llm"
    assert "".join(e["choices"][0]["delta"]["content"] for e in middle) == "Linux is."
    assert last["choices"][0] == {"index": 0, "delta": {}, "finish_reason": "stop"}
    assert usage["choices"] == [] and usage["usage"]["total_tokens"] == 42 and done == "[DONE]"
    assert len({e["id"] for e in (first, *middle, last, usage)}) == 1


@pytest.mark.asyncio
async def test_a_stream_that_fails_has_an_error_and_no_done():
    response = await complete(GenerationUnavailable("overloaded"), stream=True)
    *_, last = events(response.text)
    assert last["error"]["message"] == GenerationUnavailable.MESSAGES["overloaded"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("body", "says"),
    [
        ({"model": "gpt-4"}, "jev-router"),
        ({"messages": []}, "messages"),
        (
            {"messages": [{"role": r, "content": "x"} for r in ("user", "assistant", "user")]},
            "keeps no conversation",
        ),
        ({"messages": [{"role": "system", "content": "x"}]}, "one user message"),
        ({"messages": [{"role": "user", "content": " "}]}, "messages.0.content"),
        ({"max_completion_tokens": 5000}, "512"),
        ({"n": 2}, "n: Input should be 1"),
    ],
)
async def test_what_the_router_cannot_do_is_refused_in_the_openai_error_shape(body, says):
    response = await complete(Generation("never"), **body)
    assert response.status_code == 400
    assert says in response.json()["error"]["message"]
    assert response.json()["error"]["type"] == "invalid_request_error"


@pytest.mark.asyncio
async def test_the_key_is_needed_and_failures_keep_their_status():
    response = await complete(Generation("never"), headers={})
    assert (response.status_code, list(response.json())) == (401, ["error"])
    response = await complete(GenerationUnavailable("overloaded", retry_after="7"))
    assert (response.status_code, response.headers["retry-after"]) == (503, "7")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method, path, status",
    [("GET", "/v1/embeddings", 404), ("POST", "/v1/models", 405)],
)
async def test_an_unknown_path_or_method_under_v1_is_an_openai_error(method, path, status):
    app = create_app(LIVE, DemoDecider(), DemoGenerator())
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.request(method, path, headers=KEY)
    assert response.status_code == status
    assert response.json()["error"]["type"] == "invalid_request_error"
    if status == 405:
        assert response.headers["allow"] == "GET"


@pytest.mark.asyncio
async def test_an_unknown_path_elsewhere_keeps_the_plain_error():
    app = create_app(LIVE, DemoDecider(), DemoGenerator())
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/nowhere")
    assert (response.status_code, response.json()) == (404, {"detail": "Not Found"})


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["max_tokens", "max_completion_tokens"])
async def test_a_null_max_tokens_takes_the_default(field):
    generator = Answer(Generation("Linux is"))
    app = create_app(LIVE, DemoDecider(), generator)
    question = {"model": "jev-router", "messages": [{"role": "user", "content": "Explain Linux"}]}
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/v1/chat/completions", json=question | {field: None}, headers=KEY
        )
    assert response.status_code == 200
    assert generator.asked[2] == ChatRequest.model_fields["max_tokens"].default


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("unset", "given"),
    [("max_tokens", "max_completion_tokens"), ("max_completion_tokens", "max_tokens")],
)
async def test_a_null_limit_does_not_hide_the_one_that_was_set(unset, given):
    """`max_tokens: null` beside `max_completion_tokens: 64` was answered with the default 192."""
    generator = Answer(Generation("Linux is"))
    app = create_app(LIVE, DemoDecider(), generator)
    question = {"model": "jev-router", "messages": [{"role": "user", "content": "Explain Linux"}]}
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/v1/chat/completions", json=question | {unset: None, given: 64}, headers=KEY
        )
    assert response.status_code == 200 and generator.asked[2] == 64


@pytest.mark.asyncio
async def test_a_null_stream_is_no_stream_as_in_openais_api():
    """A wrapper that passes `stream=None` on sends `"stream": null`, which was refused with 400."""
    response = await complete(Generation("Linux is"), stream=None, stream_options=None, n=None)
    assert response.status_code == 200 and response.json()["object"] == "chat.completion"


@pytest.mark.asyncio
async def test_a_null_include_usage_is_one_that_was_not_sent():
    """`"stream_options": null` was fine and `{"include_usage": null}` a 400."""
    response = await complete(
        Generation("Linux is.", 40, 2), stream=True, stream_options={"include_usage": None}
    )
    assert response.status_code == 200
    *_, last, done = events(response.text)
    assert last["choices"][0]["finish_reason"] == "stop" and done == "[DONE]", "no usage chunk"


async def ask_with(content):
    generator = Answer(Generation("Linux is"))
    app = create_app(LIVE, DemoDecider(), generator)
    question = {"model": "jev-router", "messages": [{"role": "user", "content": content}]}
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post("/v1/chat/completions", json=question, headers=KEY), generator


@pytest.mark.asyncio
async def test_a_message_of_text_parts_is_one_question():
    parts = [{"type": "text", "text": "Explain"}, {"type": "text", "text": "Linux"}]
    response, generator = await ask_with(parts)
    assert response.status_code == 200
    assert generator.asked[0] == "Explain\nLinux"


@pytest.mark.asyncio
async def test_a_part_that_is_not_text_is_refused():
    parts = [{"type": "image_url", "image_url": {"url": "data:,"}}]
    response, generator = await ask_with(parts)
    assert response.status_code == 400
    assert not hasattr(generator, "asked")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "content",
    [
        [{"type": "image_url", "image_url": {"url": "data:,"}}],
        [{"type": "text", "text": "What is this?"}, {"type": "input_audio", "input_audio": {}}],
        [{"type": "text"}],
        None,
        7,
    ],
)
async def test_content_that_is_no_text_is_refused_as_what_the_caller_sent(content):
    """The error for a list with an image was "messages.0.content.str: Input should be a valid
    string": no such field exists, and a list of text parts would have been right."""
    response, _ = await ask_with(content)
    message = "messages.0.content: Input should be text or a list of text parts"
    assert (response.status_code, response.json()["error"]["message"]) == (400, message)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "content, max_tokens, message",
    [
        ("   ", 192, "messages.0.content: Value error, Question cannot be blank"),
        ("x" * 4001, 192, "messages.0.content: String should have at most 4000 characters"),
        ("Explain Linux", 8, "max_tokens: Input should be greater than or equal to 16"),
    ],
)
async def test_an_invalid_question_names_the_field_the_caller_sent(content, max_tokens, message):
    question = {"model": "jev-router", "messages": [{"role": "user", "content": content}]}
    app = create_app(LIVE, DemoDecider(), DemoGenerator())
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/v1/chat/completions", json=question | {"max_tokens": max_tokens}, headers=KEY
        )
    assert response.status_code == 400
    assert response.json()["error"]["message"] == message


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["max_tokens", "max_completion_tokens"])
@pytest.mark.parametrize(
    ("limit", "message"),
    [
        (8, "Input should be greater than or equal to 16"),
        (513, "Input should be less than or equal to 512"),
    ],
)
async def test_a_limit_out_of_range_is_named_as_the_caller_named_it(field, limit, message):
    """`max_completion_tokens: 8` was refused as `max_tokens`, which the caller had not sent."""
    response = await complete(Generation("never"), **{field: limit})
    assert response.status_code == 400
    assert response.json()["error"]["message"] == f"{field}: {message}"


@pytest.mark.asyncio
async def test_a_body_that_is_not_json_is_named_as_such():
    app = create_app(LIVE, DemoDecider(), DemoGenerator())
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/v1/chat/completions",
            content=b'{"model": "jev-router",',
            headers=KEY | {"Content-Type": "application/json"},
        )
    assert response.status_code == 400
    assert response.json()["error"]["message"] == "The request body is not valid JSON"


@pytest.mark.asyncio
@pytest.mark.parametrize("n", [1, None])
async def test_one_answer_may_be_asked_for_explicitly(n):
    response = await complete(Generation("Linux is"), n=n)
    assert response.status_code == 200 and len(response.json()["choices"]) == 1


@pytest.mark.asyncio
async def test_the_model_list_has_every_field_of_openais_model_object():
    app = create_app(LIVE, DemoDecider(), DemoGenerator())
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        first = (await client.get("/v1/models", headers=KEY)).json()
        again = (await client.get("/v1/models", headers=KEY)).json()
    assert first["object"] == "list" and first == again
    (model,) = first["data"]
    assert set(model) == {"id", "object", "created", "owned_by"}
    assert (model["id"], model["object"]) == ("jev-router", "model")
    assert isinstance(model["created"], int) and model["created"] > 1_700_000_000


@pytest.mark.asyncio
async def test_a_body_too_large_is_refused_in_the_openai_error_shape():
    app = create_app(LIVE, DemoDecider(), DemoGenerator())
    transport = httpx.ASGITransport(app)
    big = {"model": "jev-router", "messages": [{"role": "user", "content": "x" * 20000}]}
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post("/v1/chat/completions", json=big, headers=KEY)
        plain = await client.post("/api/chat", json={"question": "x" * 20000}, headers=KEY)
    assert response.status_code == 413
    assert response.json()["error"] == {
        "message": "Request body exceeds 16 KiB",
        "type": "invalid_request_error",
        "param": None,
        "code": None,
    }
    assert plain.json() == {"detail": "Request body exceeds 16 KiB"}
