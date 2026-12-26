# Architecture and request flow

```mermaid
flowchart TD
    UI[Browser or OpenAI client: one question] --> API[FastAPI: size, key, rate and capacity limits]
    API --> Config{Exact configuration allowlist?}
    Config -->|yes| Direct[Python configuration answer]
    Config -->|no| Search[Lexical retrieval: up to 3 bundled passages]
    Search --> Cache{Decided before?}
    Cache -->|no| Guards{Within budget, and Jev not failing?}
    Guards -->|yes| Jev[Hosted Jev: Choice + Noul + relevance Scores]
    Cache -->|yes| Policy[Python uncertainty and relevance policy]
    Jev --> Policy
    Guards -->|no| Fallback{ROUTER_FALLBACK}
    Jev -->|failed| Fallback
    Fallback -->|clarify| Clarify[Clarification, or a word on what is wrong]
    Fallback -->|rules| Rules[Keyword rules, named as such]
    Policy -->|accepted general question| Qwen[Local gateway -> Qwen on Apple GPU]
    Policy -->|accepted project question| RAG[Qwen with selected passages]
    Policy -->|uncertain or missing context| Clarify
    Rules --> Qwen
    Rules --> RAG
    Rules --> Clarify
    Direct --> Result[Decision first, then the answer as it is written]
    Qwen --> Result
    RAG --> Result
    Clarify --> Result
```

The application uses the official `typesafe-sdk` asynchronous client. A single Jev
request batches route selection, missing-context probability, and one relevance Score
per candidate passage. The model ID is pinned to `jev-1.13.0`; response IDs are recorded
in evaluations. Choice and Score confidence are distribution summaries, not independent
correctness guarantees. Noul exposes a probability, not a separate confidence value.

The policy uses a demonstration confidence floor of 0.65 and a missing-context
probability threshold of 0.65. Retrieval requires at least one passage scoring 1.2
on a 0–2 relevance rubric. These thresholds need domain-specific validation before
production use. The small published suite is not sufficient to calibrate them.

Qwen receives a system instruction plus the independent user question. Retrieval
answers also receive selected source passages with filenames. Filenames displayed in
the inspector indicate supplied context; they do not prove every generated assertion
is grounded. Automated answer-quality and citation verification are future work.

Demo mode substitutes deterministic rules and reference text. Its probability values
are artificial fixtures and its latency is not a Jev measurement. Live mode makes paid
hosted API requests and requires server-side credentials. The TypeSafe key never
travels to the browser; the local router key authenticates browser requests.

The knowledge store is three application-owned Markdown files. Retrieval is lexical
cosine similarity over word counts, not embeddings or a vector database. It can miss
paraphrases; absence of useful passages results in clarification. There is no remote
document ingestion, shell execution, infrastructure modification, or agent tool loop.

## Where things are

| Module | What it does |
|---|---|
| `web.py`, `limits.py`, `turn.py` | The body limit, the headers, and one question's slot from start to end |
| `pipeline.py` | From a question to an answer, whole or in pieces |
| `decision.py`, `policy.py` | The Jev call and the keyword rules; what is certain enough to act on |
| `guards.py` | The cache, the daily budget and the breaker, each a decider around another |
| `generation.py` | The local model, and why it gave no answer |
| `streaming.py`, `openai_api.py` | The two shapes of a streamed answer, and the OpenAI API |
| `metrics.py`, `accesslog.py` | What is counted and logged, and that no question is |
| `inputs.py` | The fingerprint of what Jev is sent, which ties the published results to the code |

A slot is given back however a request ends: answered, failed, timed out, or left by the caller. A
caller that hangs up stops the generation. A Jev call already under way finishes, so that its decision is
remembered for the next caller of that question; with `ROUTER_CACHE_ENTRIES=0` it is stopped too.
`tests/test_server.py` does this over a real connection.
