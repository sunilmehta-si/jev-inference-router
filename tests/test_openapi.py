import httpx
import pytest

from jev_router.app import create_app
from jev_router.config import Settings
from jev_router.models import ChatResponse


@pytest.mark.asyncio
async def test_the_described_response_is_the_one_sent():
    app = create_app(Settings())
    chat = app.openapi()["paths"]["/api/chat"]["post"]["responses"]
    schema = chat["200"]["content"]["application/json"]["schema"]
    assert schema == {"$ref": "#/components/schemas/ChatResponse"}
    assert {"401", "413", "422", "429", "503", "504"} <= set(chat)
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        for question in ("Explain Linux", "How do I set up this router?", "Fix it"):
            body = (await client.post("/api/chat", json={"question": question})).json()
            assert set(body) == set(ChatResponse.model_fields)


@pytest.mark.asyncio
async def test_the_described_errors_of_the_openai_api_are_the_ones_sent():
    """The page had FastAPI's 422 for it, with a `detail` list; the router answers 400, `error`."""
    app = create_app(Settings())
    spec = app.openapi()
    described = spec["paths"]["/v1/chat/completions"]["post"]["responses"]
    assert set(described) == {"200", "4XX", "5XX"}
    transport = httpx.ASGITransport(app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        refused = await client.post("/v1/chat/completions", json={"model": "jev-router"})
    assert refused.status_code == 400
    for status in ("4XX", "5XX"):
        schema = described[status]["content"]["application/json"]["schema"]
        assert schema == {"$ref": "#/components/schemas/OpenAIErrorResponse"}
    schemas = spec["components"]["schemas"]
    body = refused.json()
    assert set(schemas["OpenAIErrorResponse"]["properties"]) == set(body)
    assert set(schemas["OpenAIError"]["properties"]) == set(body["error"])
