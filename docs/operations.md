# Operations and boundaries

## Is it well?

- `/healthz`: the process runs. Use it for liveness.
- `/readyz`: the local model's gateway answers and accepts `LLM_API_KEY`; 503 with the reason if
  not. Jev is not asked, since every call to it is paid, but `"jev": "paused"` says that its last
  calls failed. The result is kept for five seconds, so probes do not load the gateway.
- `python -m jev_router check`: the configuration is valid.

## What a caller can get

| Status | Meaning |
|---|---|
| 200 | An answer. Its `route` is `clarify` when the router asks back, also when Jev is unavailable |
| 401 | The key is not `ROUTER_API_KEY`. It is checked before the rest of the request |
| 408 | The body did not arrive within 10 seconds |
| 413 | The body is over 16 KiB; a declared size is refused before it is read |
| 422 | The question is blank or over 4000 characters, or `max_tokens` is not 16 to 512 |
| 429 | Too many questions this minute, or at once. `Retry-After` says when there is room |
| 500 | A mistake in the router itself; the server's log has the traceback |
| 503 | The local model gave no answer; the text says why |
| 504 | The answer took longer than `REQUEST_TIMEOUT_SECONDS` |

`/v1/chat/completions` has 400 in place of 422. In a stream, a failure after the start is the last
event, with the same status in it.

## When Jev fails

A failure never becomes a made-up decision. With `ROUTER_FALLBACK=clarify` the caller is told that
Jev is unavailable; with `rules` the keyword rules choose, `policy_reason` is `fallback_rules`, and no
probabilities are shown. `router_jev_failures_total` has the reason:

| Reason | What happened |
|---|---|
| `auth` | The key was not accepted |
| `rate_limited` | Jev asked to slow down |
| `timeout` | No decision within `DECISION_TIMEOUT_SECONDS`, or Jev itself gave up on the call (408) |
| `unreachable` | No connection |
| `upstream_error` | Jev answered with a server error |
| `rejected` | Jev did not accept the request |
| `invalid_response` | An answer without a usable decision |
| `circuit_open` | Not asked, because the last calls failed |
| `budget` | Not asked, because today's budget is used up |

The SDK retries once, and not at all when Jev asks for a longer wait than the deadline allows.

## Metrics

`/metrics` needs no key and has no question, answer or key in it.

| Metric | Meaning |
|---|---|
| `router_requests_total` | Questions by `route` and `outcome` |
| `router_rejected_total` | Requests refused before any routing, by `reason` |
| `router_request_seconds` | Time for the whole answer |
| `router_first_text_seconds` | Time to the first text of a streamed answer |
| `router_decision_seconds` | Time for a decision from Jev |
| `router_jev_failures_total` | Questions without a decision, by `reason` |
| `router_jev_circuit_open` | 1 while Jev is not asked because its last calls failed |
| `router_jev_input_tokens_total` | Tokens that Jev bills |
| `router_jev_spent_today_usd` | Today's estimated cost, while a budget is set |
| `router_decision_cache_total` | Decisions remembered or shared with a call already deciding the same question (`hit`), or not (`miss`) |
| `router_rules_agreement_total` | How often the free keyword rules would have chosen the same route |
| `router_generation_failures_total` | Questions the local model left open, by `reason` |
| `router_llm_tokens_total` | Tokens the local model reported, by `kind` |
| `router_truncated_answers_total` | Answers cut off at `max_tokens` |
| `router_build_info` | The version, and the fingerprint of what Jev is sent |

`router_rules_agreement_total` is worth a look before paying for Jev in earnest: when the rules agree
almost always, they may be enough for your questions.

[alerts.yaml](../deploy/prometheus/alerts.yaml) has alerts for an outage that lasts, a refused key, a
spent budget and a failing model. `make alerts-check` runs their tests.

## Log

One JSON line for each request, with its route, reason, timing and outcome, and `jev_failure` when
there was one. No question, answer or key is logged. `X-Request-ID` is taken from the caller or made
up, and returned. A `client_gone` outcome is a caller that hung up: its generation was stopped, and a Jev call
under way finished and was remembered (stopped too with `ROUTER_CACHE_ENTRIES=0`).

## Kubernetes

[router.yaml](../deploy/kubernetes/router.yaml) runs the router in demo mode until you give it a
Secret. It needs Kubernetes 1.30 or newer. Only pods labelled `jev-router-client: "true"` reach it,
so give Prometheus that label too. CI applies the file to a kind cluster and replaces the pod while
it is being asked. For anything public add TLS and an authenticated ingress.

## Secrets and publishing

`.env`, `.env.*`, `typesafe.txt`, virtual environments, and runtime files are ignored by Git, and
Docker's context excludes every `.env` file. `.env.example` has empty placeholders.
`scripts/check_secrets.py` checks the Git index and all of the history against the keys in your `.env`
without printing them (it names a key that is too short to look for), and CI checks for private file
names and common credential prefixes. This is a targeted check, not a credential scanner. Revoke a
compromised key with its provider.

Use your own data and service access. TypeSafe's SDK license and hosted service terms are separate.
This application does not expose TypeSafe as a standalone proxy or train an imitation model from its
outputs. Do not publish private account details, proprietary logs, or credentials.
