# API

Send `Authorization: Bearer <ROUTER_API_KEY>` when the router has a key, as it always does in live
mode. The field-by-field description is at `/docs` on a running router. The curl examples below are run by
the tests.

## Ask, and read the answer as it is written

```sh
curl -N http://127.0.0.1:8100/api/chat/stream --json '{"question": "Explain Linux"}'
```

One JSON object a line: `decision` as soon as the route is known, then `text` pieces, then `done`.

```json
{"type": "decision", "route": "local_llm", "policy_reason": "accepted", ...}
{"type": "text", "text": "Linux "}
{"type": "text", "text": "is "}
{"type": "done", "truncated": false, "usage": {...}, "timing": {...}}
```

A stream that fails after its start ends with `{"type": "error", "status": 503, "detail": "..."}`. One
that ends with neither `done` nor `error` was cut off on the way.

## Ask, and get the whole answer

```sh
curl http://127.0.0.1:8100/api/chat --json '{"question": "Explain Linux", "max_tokens": 192}'
```

## With an OpenAI client

```sh
curl http://127.0.0.1:8100/v1/chat/completions \
  --json '{"model": "jev-router", "messages": [{"role": "user", "content": "Explain Linux"}]}'
```

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8100/v1", api_key="your ROUTER_API_KEY")
answer = client.chat.completions.create(
    model="jev-router", messages=[{"role": "user", "content": "Explain Linux"}]
)
print(answer.choices[0].message.content, answer.router["route"])
```

`stream` and `stream_options.include_usage` work too, and `content` may be a list of text parts. The route, the reason and the decision are in the
response's `router` field; in a stream, in the first chunk's.

Two things differ from a model's own API. The router answers one question at a time, so a conversation
or a system message is refused with 400, and not silently shortened; so is `n` above 1. And parameters that it does not
use, such as `temperature`, are accepted and have no effect.
