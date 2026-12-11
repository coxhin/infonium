.PHONY: install dev api ui agent protocol check test

API_PORT ?= 8710
UI_PORT ?= 5173

install:
	uv sync
	pnpm --dir web install

dev: agent
	$(MAKE) -j2 api ui

api:
	uv run --env-file .env uvicorn infonium.api:app --reload --port $(API_PORT)

ui:
	API_PORT=$(API_PORT) pnpm --dir web dev --port $(UI_PORT)

# The script the service writes into every kept page it serves, built from web/src/pageagent.
agent:
	pnpm --dir web exec vite build --config vite.agent.config.ts --logLevel warn

protocol:
	uv run python -m infonium.plugin_manifest > protocol/plugins/v1/manifest.json
	uv run infonium-protocol --connectors > protocol/plugins/v1/openapi.json
	uv run infonium-protocol > protocol/openapi.json
	pnpm --dir web exec openapi-typescript ../protocol/openapi.json -o src/protocol.d.ts

check:
	uv run python -m infonium.plugin_manifest | diff - protocol/plugins/v1/manifest.json
	uv run ruff check
	uv run ruff format --check
	uv run mypy
	pnpm --dir web exec tsc --noEmit
	uv run infonium-protocol --connectors | diff - protocol/plugins/v1/openapi.json
	uv run infonium-protocol | diff - protocol/openapi.json
	pnpm --dir web exec openapi-typescript ../protocol/openapi.json | diff - web/src/protocol.d.ts
	built=$$(mktemp -d); \
	pnpm --dir web exec vite build --config vite.agent.config.ts --logLevel warn --outDir "$$built" \
		|| { echo "web/src/pageagent does not build: see above"; rm -rf "$$built"; exit 1; }; \
	diff "$$built/pageagent.js" src/infonium/pageagent.js \
		|| { echo "src/infonium/pageagent.js is not what web/src/pageagent builds: run make agent"; \
		rm -rf "$$built"; exit 1; }; rm -rf "$$built"
	uv run pytest -q tests/test_web_look.py tests/test_web_storage.py

test:
	uv run pytest
