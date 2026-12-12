# CLAUDE.md

This file guides Claude Code (claude.ai/code) when working in this repository.

## What this is

The MCP server for [Adiresy](https://adiresy.mg), a building-level address system
for Madagascar. Every building has a code such as `101-5EAR-01135` (District
number, Commune abbreviation, building serial). The server lets an AI assistant
turn people's words into landmarks, zones and codes, and plan routes. It is a
thin, stateless layer over the Adiresy HTTP API: **all logic and data stay in
the API**. This server validates input, calls the API with the caller's key, and
shapes the answer.

The API (Django) is a separate, private repository. Never assume you can change
it from here; when a tool needs something the API lacks, say so.

This repository is public (MIT). Nothing private goes in it: no keys, no real
user data, no internal eval sets, no production hostnames beyond `adiresy.mg`.

## Commands

```bash
uv run --frozen pytest -q          # make test: contract + scenario tests, mocked API
uv run --frozen ruff check .       # make lint also runs ruff format --check and the widget typecheck
uv run --frozen ruff format .      # make format
cd widget && npm ci && npm run build   # make widget: writes src/adiresy_mcp/static/map.html (gitignored)
make test-e2e                      # opt-in, against a running API; key from .env.local
uv run --frozen adiresy-mcp        # Streamable HTTP on 127.0.0.1:8765/mcp
uv run --frozen adiresy-mcp --stdio  # stdio, key in ADIRESY_API_KEY
```

Run one test: `uv run --frozen pytest tests/test_tools.py -k resolve_code -q`.

## Layout

- `src/adiresy_mcp/server.py`: builds the `MCPServer` (mcp SDK 2.x), its
  instructions, resources and the Streamable HTTP app with DNS rebinding
  protection.
- `src/adiresy_mcp/tools/`: one module per family (`addresses`, `landmarks`,
  `search`, `routes`), each with a `register(server, settings, ui)` function.
- `common.py`: the caller's key, the API client per call, the shared output
  models (admin chain, codes, landmarks), attribution.
- `client.py`: `AdiresyClient` over httpx; unwraps the API's
  `{"status": "ok", "data": ...}` envelope and maps HTTP errors to `ToolError`.
- `validation.py`: input checks that run before any API call.
- `config.py`: every setting and limit, with a named default. No bare numbers in
  the tools.
- `resources.py`: `adiresy://admin-hierarchy`, `adiresy://code-format`,
  `adiresy://landmark-classes`, plus the `read_resource` tool fallback.
- `widget.py` and `widget/`: the in-chat map (MCP Apps, `ui://adiresy/map`).
  Leaflet, bundled into one HTML file by esbuild. App-only tools:
  `pick_building`, `map_shapes`, `map_tile`.
- `scripts/claude-desktop-local.sh`: runs the server over stdio for Claude
  desktop, reading the key from `.env.local`.

## Conventions

- **Tool shape:** validate first (`validation.InvalidInput` becomes a
  `ToolError`), then one or a few API calls, then return
  `Annotated[CallToolResult, SomeModel]`: structured content matching the model
  plus a short text block for clients that only read text. Read-only tools carry
  `READ_ONLY` annotations; `send_feedback` is the only one that writes.
- **Descriptions** start with « Use this when… » so the model picks the right
  tool, and say what to do next (ask the question, send the pick link).
- **Honesty rules** live in the server instructions and the tool texts: never
  guess a person's house (send `pick_url`), never complete or invent a code,
  say that travel times are estimates and that car times stand in for
  motorbikes, credit OpenStreetMap when listing places. Keep them when you
  change a tool.
- **Errors** never suggest a code. An example code next to a mistyped one reads
  as the answer.
- **Keys:** per caller, from `X-Adiresy-Key` or `Authorization: Bearer`;
  `ADIRESY_API_KEY` only for stdio. Never log or print a key. `.env.local` is
  gitignored; keep it that way.
- **Widget:** the host sandboxes it with a CSP that only allows the site
  (`PUBLIC_SITE_URL`) as a resource domain. No MapLibre (it needs blob workers).
  Anything else the map needs comes through an app-only tool. Basemap tiles come
  from the site's `/api/basemap/` route, or through `map_tile` when the host
  blocks even that.

## Wording

- Region, District, Commune and Fokontany are always capitalised in text a
  person reads.
- No em dashes in copy, descriptions or docs.
- Answers to people are in French by default; Malagasy text from the API is a
  draft still being checked by a native speaker, and the tools say so. Do not
  write new Malagasy wording here.
- Directions use landmarks and kinds of road (Grand axe, Route de quartier,
  Voie locale, Petite rue), never street names.

## Tests

- `tests/test_tools.py`: contract tests per tool through the real HTTP app,
  with the API mocked via `common.api_transport`.
- `tests/test_scenarios.py`: the questions in `tests/scenarios/questions.csv`,
  replayed against API answers recorded in `tests/scenarios/S0x.json`. The
  recordings come from the API's own scenario tests on a made-up town. When the
  API changes a response, record again there and copy the files here; do not
  edit the JSON by hand.
- `tests/e2e/`: skipped unless `ADIRESY_E2E_KEY` is set. Defaults to a local
  API; never point it at production.

## Releases and deployment

The main Adiresy repository takes this repo as a flake input
(`adiresy-mcp-server`) and builds it with nix; its NixOS module serves it at
`https://adiresy.mg/mcp`. A change here reaches production only after that
input is bumped there and deployed. When you add or upgrade a Python
dependency, the nix build pins wheels by hash in that repository too; say so in
the change.
