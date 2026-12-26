# Jev Inference Router

[![Test and build](https://github.com/sunilmehta-si/jev-inference-router/actions/workflows/ci.yml/badge.svg)](https://github.com/sunilmehta-si/jev-inference-router/actions/workflows/ci.yml)

An observable decision layer for local GPU inference. **TypeSafe Jev chooses the
handler; Python applies the policy; local Qwen generates the answer.**

Built by [Sunil Mehta](https://github.com/sunilmehta-si), alongside
[llm-inference-platform](https://github.com/sunilmehta-si/llm-inference-platform).

![Offline demonstration of the chat and decision inspector](docs/images/router-demo.png)

*Screenshot uses explicitly labeled offline fixtures. Live results are published separately.*

## What it demonstrates

- Hosted Jev **Choice**, **Noul**, and **Score** questions batched in one API call.
- Routing to local Qwen, project-document retrieval, or clarification, under a policy that is plain
  Python and settable.
- The decision is shown as soon as it is made, and the answer as the model writes it.
- An OpenAI-compatible API, with the route beside the answer.
- It keeps going when Jev fails: a breaker for outages, an optional fallback to keyword rules, a daily
  budget, and a cache, so a repeated question is not paid for twice.
- Work that stops when the caller leaves: the generation is cancelled. A Jev call already under way finishes and is
  remembered for the next caller of that question (with `ROUTER_CACHE_ENTRIES=0` it is cancelled too).
- Metrics, alerts and a log that say why something failed, and never contain a question or a key.
- Reproducible comparisons against simple rules and local Qwen classification, with the
  [uncertainty behind each score](evaluations/analysis.md).
- A non-root, read-only container and a Kubernetes manifest, both started and asked questions in CI.

## Try without credentials

```sh
git clone https://github.com/sunilmehta-si/jev-inference-router.git
cd jev-inference-router
make setup
make demo
```

Open **http://127.0.0.1:8100/**. Offline mode uses deterministic fixtures and does not
call Jev or generate LLM answers. No key or GPU is required for this mode.

## Use live Jev and your GPU

Copy `.env.example` to `.env`, set `ROUTER_MODE=live`, and configure your TypeSafe,
router, and local gateway keys. Start the companion Qwen engine and gateway, then
run `make serve`. In the UI, enter **ROUTER_API_KEY**, never the TypeSafe key.

Follow the [complete local walkthrough](docs/local-walkthrough.md) for exact commands.
Jev runs through a hosted API; Qwen runs natively on Apple Silicon through vllm-metal.
The TypeSafe key stays server-side in the ignored private `.env` file.

## Measured demonstration results

Fixed suite: **24 manually labeled synthetic questions**, 8 per intended route.
Measured on 6 October 2026 from India, with Jev 1.13.0 and local Qwen2.5-7B 4-bit
on an Apple M5 Pro. Results are application-specific, not a general model benchmark.

| Decision system | Expected routes matched | p50 routing latency | p95 routing latency |
|---|---:|---:|---:|
| Jev plus routing policy | 22/24 (91.7%) | 387 ms | 491 ms |
| Local Qwen JSON classification | 21/24 (87.5%) | 1,693 ms | 3,240 ms |
| Simple keyword rules | 22/24 (91.7%) | Not instrumented | Not instrumented |

Jev correctly selected retrieval on two documentation questions, but the confidence
policy abstained at 0.59 and 0.64. Rules instead misrouted two clarification cases.
There were **0 selected-route disagreements in 24 reversed-option checks**. This
suite does not establish robust calibration or general superiority over rules: with 24 questions,
22 right means somewhere between 74% and 98%. [The analysis](evaluations/analysis.md) also shows that
Jev's own choice was right every time, and what other confidence limits would have done.

The Qwen baseline generates a JSON label; Jev returns distributions and relevance
scores. Their work differs, so the latency comparison is not a universal speed claim.
The estimated cost of 48 Jev calls was **$0.00213503**, using reported input tokens
and public pricing, excluding retries. Both Jev and Qwen returned valid results for
all 24 primary evaluation requests after the local engine was started.

See [methodology and failure cases](evaluations/README.md),
[raw live results](evaluations/live-results.json), and
[four-route end-to-end evidence](evaluations/end-to-end.json).

## Verify

```sh
make check          # lint, formatting and the tests
make alerts-check   # the alert rules, with promtool in Docker
make secrets        # configured keys absent from Git index and history
make evaluate       # offline fixtures, no API calls
make evaluate-live  # 48 Jev calls + 24 local Qwen classification calls
```

Container demo:

```sh
docker build -t jev-inference-router:local .
docker run --rm -p 127.0.0.1:8100:8100 jev-inference-router:local
```

The container packages the router, UI, and documents, not a GPU engine. Live use in
Docker Desktop needs `--env-file .env` and
`-e LLM_BASE_URL=http://host.docker.internal:8000/v1`.

The released image is `ghcr.io/sunilmehta-si/jev-inference-router`, for amd64 and arm64, with an
attestation of where it was built. For Kubernetes see
[deploy/kubernetes/router.yaml](deploy/kubernetes/router.yaml).

## Design and limits

| Page | What is in it |
|---|---|
| [API](docs/api.md) | Asking, streamed or not, and with an OpenAI client |
| [Configuration](docs/configuration.md) | Every setting and its default |
| [Operations](docs/operations.md) | Health, statuses, failures, metrics, alerts, Kubernetes |
| [Architecture](docs/architecture.md) | The path of a question, and where each part is |
| [Local walkthrough](docs/local-walkthrough.md) | Running it with Jev and your own GPU |

This is a portfolio demonstration with single-process limits and a small lexical
knowledge store. It does not execute infrastructure changes. Generated citations
are not independently verified. Public cloud hosting is not deployed. Confidence
thresholds are starting values, not production-calibrated guarantees.

Application code is MIT licensed. Jev is a separately hosted service under TypeSafe's
terms. The official SDK is used as a dependency, not copied into this repository.

- [TypeSafe API](https://docs.typesafe.ai/api)
- [Jev model limitations](https://docs.typesafe.ai/model-jaggedness/jev-1.13)
- [Official Python SDK](https://github.com/typesafe-ai/typesafe-sdk-python)

## Related projects

Other open-source infrastructure work by [Sunil Mehta](https://github.com/sunilmehta-si):

- [agentic-code-review-tool](https://github.com/sunilmehta-si/agentic-code-review-tool): Scanner-grounded AI code review for the whole pull request: app, infrastructure and AI/agent code.
- [k8s-gpu-scheduler-benchmark](https://github.com/sunilmehta-si/k8s-gpu-scheduler-benchmark): Benchmarks Kubernetes GPU schedulers (default, Kueue, Volcano, KAI) in simulation and on real clusters.
- [ai-devsecops-cicd](https://github.com/sunilmehta-si/ai-devsecops-cicd): Reference DevSecOps pipeline for LLM and AI-agent services: AI security tests, SBOM/AI-BOM, signing, admission policy.
- [llm-inference-platform](https://github.com/sunilmehta-si/llm-inference-platform): GPU-backed LLM serving with a streaming gateway, monitoring and reproducible benchmarks.
