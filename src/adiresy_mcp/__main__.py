"""`adiresy-mcp`: Streamable HTTP on MCP_HOST:MCP_PORT at /mcp (behind nginx),
or `adiresy-mcp --stdio` for a local client, with the key in ADIRESY_API_KEY."""

import sys

import uvicorn

from .config import Settings
from .server import build_app, build_server


def main() -> None:
    settings = Settings.from_env()
    if "--stdio" in sys.argv[1:]:
        build_server(settings).run("stdio")
        return
    uvicorn.run(
        build_app(settings),
        host=settings.host,
        port=settings.port,
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
    )


if __name__ == "__main__":
    main()
