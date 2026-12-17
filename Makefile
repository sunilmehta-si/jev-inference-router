.PHONY: setup check serve demo evaluate evaluate-live secrets
PY = .venv/bin/python

setup:
	python3 -m venv .venv
	$(PY) -m pip install -e '.[dev]' -c requirements-tested.txt

check:
	.venv/bin/ruff check .
	.venv/bin/ruff format --check .
	.venv/bin/pytest -q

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
