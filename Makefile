.PHONY: test lint format widget test-e2e

# Contract and scenario tests against a mocked API.
test:
	uv run --frozen pytest -q

lint:
	uv run --frozen ruff check .
	uv run --frozen ruff format --check .
	cd widget && npm run typecheck

format:
	uv run --frozen ruff format .

# The map shown in MCP Apps hosts, served from src/adiresy_mcp/static/map.html.
widget:
	cd widget && npm ci && npm run build

# The server against a running Adiresy API (http://127.0.0.1:8000 unless
# API_INTERNAL_URL says otherwise). Opt-in; the key comes from .env.local.
test-e2e:
	set -a && . ./.env.local && set +a && \
	ADIRESY_E2E_KEY="$${ADIRESY_E2E_KEY:-$$ADIRESY_MCP_KEY}" \
	uv run --frozen pytest -q tests/e2e
