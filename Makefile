.PHONY: setup check alerts-check serve demo evaluate evaluate-live secrets
PY = .venv/bin/python
PROMETHEUS = prom/prometheus:v3.16.0@sha256:e04987641b57704f408e31f6373ba4138ecf27cb4a165d24aabb6c38fddd0f06

setup:
	python3 -m venv .venv
	$(PY) -m pip install -e '.[dev]' -c requirements-tested.txt

check:
	.venv/bin/ruff check .
	.venv/bin/ruff format --check .
	.venv/bin/pytest -q

# promtool comes with the Prometheus image.
alerts-check:
	docker run --rm --volume "$(CURDIR)/deploy/prometheus:/rules:ro" --entrypoint promtool $(PROMETHEUS) test rules /rules/alerts_test.yaml

serve:
	$(PY) -m jev_router

demo:
	ROUTER_MODE=demo ROUTER_API_KEY= $(PY) -m jev_router

evaluate:
	$(PY) scripts/evaluate.py --mode demo

evaluate-live:
	$(PY) scripts/evaluate.py --mode live --include-qwen --reverse-options

secrets:
	$(PY) scripts/check_secrets.py
