SHELL := /bin/sh
PYTHON ?= python3

.PHONY: ci test js-test demo serve docker-build docker-up docker-down

ci:
	./scripts/ci.sh

test:
	$(PYTHON) -m unittest discover -s tests -v

js-test:
	node tests/test_whatif.js
	node tests/test_airport_compare.js
	node tests/test_dynamic_sim.js
	node tests/test_feedback_core.js
	node tests/test_permissions.js
	node tests/test_acl_detail.js
	node tests/test_acl_trend.js

demo:
	./scripts/run_demo.sh

serve:
	./scripts/serve_demo.sh

docker-build:
	docker build -t airport-digital-twin-demo:local .

docker-up:
	docker compose up --build

docker-down:
	docker compose down
