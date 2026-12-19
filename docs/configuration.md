# Configuration

Every setting is an environment variable, also read from a `.env` file. One that is unset or blank
keeps its default. `python -m jev_router check` validates them and names every mistake at once; the
router does not start with a wrong one.

| Variable | Default | Meaning |
|---|---|---|
| `ROUTER_MODE` | `demo` | `demo` uses fixtures and calls nothing; `live` asks Jev and the local model |
| `ROUTER_HOST` | `127.0.0.1` | Address to listen on; the image sets `0.0.0.0` |
| `ROUTER_PORT` | `8100` | Port to listen on |
| `TYPESAFE_API_KEY` | none | Your TypeSafe key. Required in live mode; it never reaches a browser |
| `ROUTER_API_KEY` | none | The key that callers of this router send. Required in live mode |
| `LLM_API_KEY` | none | The key of the local model's gateway |
| `TYPESAFE_MODEL` | `jev-1.13.0` | The Jev model |
| `LLM_MODEL` | `mlx-community/Qwen2.5-7B-Instruct-4bit` | The local model's name |
| `LLM_BASE_URL` | `http://127.0.0.1:8000/v1` | An OpenAI-compatible address for the local model |

## The policy

| Variable | Default | Meaning |
|---|---|---|
| `ROUTE_CONFIDENCE_MIN` | `0.65` | Below this confidence the router asks for clarification |
| `ROUTE_NEEDS_CONTEXT_MAX` | `0.65` | From this missing-context probability on it asks for context |
| `ROUTE_RELEVANCE_MIN` | `1.2` | A document needs this relevance, 0 to 2, to be answered from |

The defaults are a starting point. [What 24 questions can say](../evaluations/analysis.md) shows what
other confidence limits would have done with the recorded decisions, and why that does not settle it.

## When Jev is slow, down, or too expensive

| Variable | Default | Meaning |
|---|---|---|
| `ROUTER_FALLBACK` | `clarify` | Without a decision: `clarify` says that Jev is unavailable, `rules` routes by keywords |
| `DECISION_TIMEOUT_SECONDS` | `8` | Longest wait for a decision, a retry included; less than `REQUEST_TIMEOUT_SECONDS` |
| `JEV_BREAKER_FAILURES` | `5` | After this many failures in a row Jev is not asked for a while |
| `JEV_BREAKER_SECONDS` | `30` | How long; then one question tests whether it is back |
| `JEV_DAILY_BUDGET_USD` | `0` | Stops paid decisions once the day's (UTC) have cost this much; `0` is no limit |
| `ROUTER_CACHE_ENTRIES` | `500` | Decisions to remember for repeated questions; `0` turns it off |
| `ROUTER_CACHE_SECONDS` | `600` | How long a decision is remembered |

The budget counts what Jev reports at the public price, in this process since it started. A restart
starts the count again, so also set a limit in your TypeSafe account.

## Limits

| Variable | Default | Meaning |
|---|---|---|
| `REQUEST_TIMEOUT_SECONDS` | `45` | Longest time for a whole answer, also while the process stops |
| `ROUTER_REQUESTS_PER_MINUTE` | `30` | Questions taken in any 60 seconds |
| `ROUTER_MAX_ACTIVE` | `4` | Questions answered at once |

The limits, the cache and the budget belong to one process: run one worker and one replica. The
bundled documents, which the router answers from, state the default limits. If you change a limit,
change it there as well.
