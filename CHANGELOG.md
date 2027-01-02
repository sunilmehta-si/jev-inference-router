# Changelog

All notable changes to this project. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Fixed
- `bearer KEY` is accepted: the scheme is case-insensitive. A 401 now carries `WWW-Authenticate: Bearer`.
- OpenAI clients: `max_tokens: null` takes the default, `content` may be a list of text parts, `n` above 1 is
  refused instead of answered once, `/v1/models` has `created`, and an unknown path or method under `/v1` is an
  OpenAI error. A question that is blank or too long names `messages.0.content`; a body that is not JSON says so.
- A failed Jev call that Jev turned away (key, rate limit, no connection, rejected) is shown as free, as the
  budget counts it, and not as unknown.
- `router_jev_spent_today_usd` is 0 from midnight UTC on, not from the first call after it.
- A model that fails mid-stream, which vLLM reports as an error event, is `upstream_error`, not `invalid_response`.
- A whole (not streamed) answer may take as long as `REQUEST_TIMEOUT_SECONDS`; the gateway client cut it at 35 s.
- `DECISION_TIMEOUT_SECONDS` must be less than `REQUEST_TIMEOUT_SECONDS`, or a slow Jev ends in a 504 and never in
  the fallback.
- The same question asked twice at once is paid for once: the second waits for the first call to Jev.
- A gateway's 408 or 504 is `timeout`, not `rejected` or `upstream_error`.
- `LLM_BASE_URL` with a query or a fragment is refused; the paths were added after it.
- A fixed answer no longer depends on the spacing of the question, so `What is  the router mode?` is not paid for.
- A body too large or too slow under `/v1` is refused in OpenAI's error shape.
- The latency histograms reach 120 s; Prometheus's default buckets ended at 10 s.
- The image's health check asks the port `ROUTER_PORT` sets, not always 8100.
- The Kubernetes pod starts beside a Service named `router`, whose variables set `ROUTER_PORT=tcp://...`.
- `scripts/check_secrets.py` reads `.env` as the router does, so a comment after a key no longer hides it, and
  names an `.env` that Git does not ignore instead of ending in a traceback.
- `scripts/evaluate.py --reverse-options`: a failed second call keeps the first call's decision.
- OpenAI clients: a null parameter is one that was not sent. `"stream": null` was a 400, and `"max_tokens": null`
  beside `max_completion_tokens` was answered with the default limit.
- A caller without the key gets the 401 for a body that is not JSON too; it got a 422 and was counted as `invalid`.
- A question with half a surrogate pair, or NaN in a field, is a 422. It was a 500 with the question in the server's
  traceback.
- The fixed answers and the keyword rules read the apostrophe a phone types (`router’s`) and any spacing between
  their words. Such a question was paid for at Jev, or went to the model without its documents.
- `check` refuses a `TYPESAFE_API_KEY` the SDK refuses at start (a placeholder with spaces, a key outside ASCII) and
  an `LLM_BASE_URL` with an unclosed bracket or a port that is none.
- The SDK logs no question, whatever `TYPESAFE_LOG_LEVEL` or the root logger's level was when it was imported.
- `scripts/check_secrets.py` covers the whole repository when run from a subdirectory; it printed PASS there with a
  tracked `.env`.
- `scripts/analyze.py`: a question answered by the wrong route is not also counted as clarified.
- Docs: a caller that hangs up stops the generation. A Jev call under way finishes and is remembered, unless
  `ROUTER_CACHE_ENTRIES=0`; the documents said it was stopped.
- `check` and the start refuse a `ROUTER_API_KEY` outside ASCII, which gave a 401 to every caller with the right
  key, and in live mode an `LLM_API_KEY` outside ASCII or an `LLM_BASE_URL` the HTTP client refuses
  (`http://10.0.0.300:8000/v1`), which gave 500s.
- A body that is not UTF-8 is refused like any other that is not JSON: a caller without the key gets the 401, and
  the refusal is counted.
- A streamed answer may hold U+2028, U+2029 or U+0085; it was cut there and failed.
- A gateway that redirects is `rejected` in a stream too, and token usage that cannot be read is unknown instead of
  a 500.
- A model that hangs counts in `router_generation_failures_total`, so `LocalModelFailing` fires for it. A reader too
  slow for the deadline does not count.
- `JevPaused` needs a question that failed in the last five minutes. After a short outage it went on for as long as
  nobody asked anything.
- `router_jev_input_tokens_total` counts the call of a caller who left, as the budget does.
- An `.env` below the top directory stays out of the image; `jev_router/.env` went in with its keys.
- `scripts/check_secrets.py` reads commit and tag messages and UTF-16 files, and drops the space around a key as the
  router does.
- `scripts/analyze.py` counts a failed call as a wrong answer instead of ending in a traceback, and its text follows
  the report. `scripts/evaluate.py --mode live` names what is missing in the configuration.
- The keyword rules no longer read "prefix the" and "suffix the" as a request to fix something.
- A 408 from Jev is `timeout`, not `rejected`: an outage of 408s never opened the circuit, and the budget took the
  calls for free.
- A mistake in the router itself is a 500 with a request ID, the security headers and the error shape of the API that
  was called, and its access log line has the status. It was plain text, and the log said `null`.
- OpenAI clients: a `max_completion_tokens` out of range is refused under its own name, content that is not text as
  `messages.0.content`, and the API page shows the errors `/v1/chat/completions` sends.
- A question that waits for the same question's call under way reports its own wait; `decision_ms` could be above
  `total_ms`.
- `scripts/analyze.py` uses the relevance scores a new report holds, reads a run made without `--include-qwen`, and
  marks the run's own confidence limit and the default apart.
- The help text of `router_jev_failures_total` says what it counts: questions without a decision, asked or not.
- A stream whose chunks carry `"error": null` is an answer. The first such chunk ended it as `upstream_error`.
- Enter that accepts a word in an input method (Hindi, Japanese, Chinese) no longer sends the question half written.
- `scripts/analyze.py` reads a run in which Jev decided nothing, or only one kind of question; it ended in a traceback.
  A report without questions is refused.
- `scripts/analyze.py` applies the missing-context and relevance limits the run was made with, which `scripts/evaluate.py`
  now records as `needs_context_max` and `relevance_min`. It used the defaults.
- `scripts/evaluate.py` refuses an `--output` it cannot write before the paid calls, not after them.
- `scripts/check_secrets.py` names a configured key that is too short to look for; it was called absent.
- **The router refuses to start, naming the variable, where it used to start and fail later:** on a value with quotes
  around it, which `docker run --env-file` keeps (a quoted `ROUTER_API_KEY` gave a 401 to every caller with the right
  key), and on a login in `LLM_BASE_URL` beside `LLM_API_KEY`, which was sent in the key's place.
- An `.env` that is not UTF-8 text, or cannot be read, is named in one line. `python -m jev_router`, its `check` and
  `scripts/check_secrets.py` ended in a traceback.
- `check` names a malformed `TYPESAFE_API_KEY` also when `ROUTER_API_KEY` is missing.
- A Jev call that fails after its caller has left logs no traceback; Jev's answer was in it.
- An error that a gateway sends with status 200 is `upstream_error` for a whole answer too, not `invalid_response`.
- A whole answer with half a surrogate pair in it is an answer. It was a 500, and the log and the metrics said `ok`.
- A stream whose last chunk has `"choices": null` is an answer. The caller got all of it and then an error.
- A question nested a thousand deep is a 422, not a 500, and `"include_usage": null` is one that was not sent.

## [0.3.0] - 2026-12-17

The answer is streamed, OpenAI clients can use the router, and it keeps going when Jev is slow, down or over
budget. Jev is sent exactly what it was sent when the published results were recorded, which a test now checks.

### Added
- `POST /api/chat/stream`: the decision as soon as it is made, then the answer as it is written. The page uses it.
- `POST /v1/chat/completions` and `GET /v1/models` for OpenAI clients, streamed or not, with the route beside the
  answer. A conversation is refused, since the router answers one question at a time.
- `ROUTER_FALLBACK=rules` routes by the keyword rules while Jev gives no decision, and says so.
- A breaker: after five failures in a row Jev is not asked for 30 seconds, where each question waited up to 8.
- `JEV_DAILY_BUDGET_USD`, and a cache that remembers a decision for ten minutes (`ROUTER_CACHE_ENTRIES=0` turns it
  off). The cache holds a hash of the question, not the question.
- `/readyz`, a JSON log line for each request with an ID, reasons for every failure of Jev and of the local model,
  token counts, alerts with promtool tests, and how often the free rules agree with Jev.
- Every limit and threshold is a setting. `python -m jev_router check` names everything wrong with them at once.
- A Kubernetes manifest, run on a kind cluster in CI.
- [What 24 questions can say](evaluations/analysis.md): the range behind each published score, and what other
  confidence limits would have done.
- Releases publish an image for amd64 and arm64 with an attestation.

### Changed
- An answer cut off at the token limit says so (`truncated`), and a clarification asks for what is missing.
- The limits in the documents that the router answers from are held to the code by tests.
- `make serve`, `make demo` and the image run `python -m jev_router`. `/redoc` is gone.

### Fixed
- The API documentation page was blank: the content policy blocked its scripts.
- A caller that hangs up stops the Jev call and the generation, which ran to the end for nobody.
- A decision whose token usage Jev did not report was thrown away. Its cost is now shown as unknown.
- A wait that Jev asked for could use up the whole decision deadline.
- Requests refused with 401, 413, 422 and 429 were in no metric, and `Retry-After` was always 60 seconds.
- A caller without the key got details about the request format before the 401.
- A body that never arrived held its connection open.

## [0.2.0] - 2026-12-03

Security fixes in the image, a pinned base image, and a CI check of the dependency versions against known
vulnerabilities.

### Security
- certifi 2026.10.23 (was 2026.7.22, which bundles emSign root CAs whose intermediate keys were compromised,
  GHSA-6q48-6c7w-9gw2, critical) and opentelemetry-api 1.45.2 (GHSA-mf5v-w3w3-f6cg, medium). `requirements-tested.txt`
  sets the versions the image installs, so both fixes ship in it.
- CI checks the tested dependency versions against the OSV database and fails the build on a known vulnerability.

### Changed
- The image starts from `python:3.14-slim` pinned by digest, where every build took whatever the tag pointed at that
  day; `tests/test_dockerfile.py` holds the pin, the non-root user and the install from `requirements-tested.txt`.
- Dependency updates, each release at least 14 days old: pydantic with pydantic-core, httpx2 with httpcore2, click,
  tenacity, pytest, pytest-asyncio and iniconfig.
- Dependabot waits 14 days after a release before proposing it, security updates excepted, and updates pydantic with
  pydantic-core and httpx2 with httpcore2 in one pull request, since each pins an exact version of its partner.
- Tests set the asyncio fixture loop scope, which pytest-asyncio warned was unset.

### Added
- A security policy and links to related projects.

## [0.1.0] - 2026-10-10

First tagged release.
