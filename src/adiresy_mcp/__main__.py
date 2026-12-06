"""`adiresy-mcp`: Streamable HTTP on MCP_HOST:MCP_PORT at /mcp (behind nginx),
or `adiresy-mcp --stdio` for a local client during development."""

import sys

import uvicorn

from .config import Settings
from .server import build_server


def main() -> None:
    settings = Settings.from_env()
    server = build_server(settings)
    if "--stdio" in sys.argv[1:]:
        server.run("stdio")
        return
    uvicorn.run(
        server.streamable_http_app(),
        host=settings.host,
        port=settings.port,
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
    )


if __name__ == "__main__":
    main()
