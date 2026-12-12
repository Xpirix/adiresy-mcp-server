#!/bin/sh
# The MCP server over stdio against the local stack, for Claude desktop's
# claude_desktop_config.json. The key stays in mcp/.env.local (gitignored):
# this script reads it, so the config file holds no secret.
set -eu
cd "$(dirname "$0")/.."
set -a
. ./.env.local
set +a
export ADIRESY_API_KEY="${ADIRESY_API_KEY:-${ADIRESY_MCP_KEY:-}}"
export API_INTERNAL_URL="${API_INTERNAL_URL:-http://127.0.0.1:8000}"
export PUBLIC_SITE_URL="${PUBLIC_SITE_URL:-http://localhost:3001}"
# Claude desktop starts servers with a short PATH: find uv where Homebrew puts it.
UV="$(command -v uv || echo /opt/homebrew/bin/uv)"
exec "$UV" run --quiet --frozen adiresy-mcp --stdio
