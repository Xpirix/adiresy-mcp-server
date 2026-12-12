"""Settings from the environment, each with a named default.

The service holds no data and no business logic: every number that shapes
an answer (radius caps, candidate counts) is the API's, read from
`LandmarkSettings`. The bounds here only reject bad input before it spends
the caller's quota; keep them equal to the API's documented maxima.
"""

import os
from dataclasses import dataclass, field

DEFAULT_API_URL = "http://127.0.0.1:8000"
DEFAULT_SITE_URL = "https://adiresy.mg"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_TIMEOUT_S = 10.0
# Host headers the service answers to (DNS rebinding protection). nginx
# forwards the public host; local runs use loopback.
DEFAULT_ALLOWED_HOSTS = "adiresy.mg,www.adiresy.mg,localhost:*,127.0.0.1:*"

# Input bounds: the API's documented maxima (resolve, reverse, zone).
QUERY_MIN_CHARS = 2
QUERY_MAX_CHARS = 120
AREA_MAX_CHARS = 80
MAX_CANDIDATES = 10
DEFAULT_CANDIDATES = 5
RADIUS_MAX_M = 500
DEFAULT_RADIUS_M = 150
LIMIT_MAX = 20
DEFAULT_LIMIT = 5
SEARCH_LIMIT_MAX = 20
DEFAULT_SEARCH_LIMIT = 8
DISTANCE_MAX_M = 2000
FEEDBACK_TEXT_MAX = 160
FEEDBACK_NOTE_MAX = 400
# Reference data (Regions, Districts, Commune abbreviations, landmark
# classes) changes with a boundary release: one read an hour is plenty.
RESOURCE_TTL_S = 3600


def _hosts(value: str) -> list[str]:
    return [h.strip() for h in value.split(",") if h.strip()]


@dataclass(frozen=True)
class Settings:
    api_url: str = DEFAULT_API_URL
    site_url: str = DEFAULT_SITE_URL
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    timeout_s: float = DEFAULT_TIMEOUT_S
    allowed_hosts: list[str] = field(default_factory=lambda: _hosts(DEFAULT_ALLOWED_HOSTS))
    # The server's own key (ADIRESY_API_KEY): every call over stdio, and
    # the reference resources over HTTP, which carry no caller headers. Tool
    # calls over HTTP always use the caller's key.
    service_key: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            api_url=os.environ.get("API_INTERNAL_URL", DEFAULT_API_URL).rstrip("/"),
            site_url=os.environ.get("PUBLIC_SITE_URL", DEFAULT_SITE_URL).rstrip("/"),
            host=os.environ.get("MCP_HOST", DEFAULT_HOST),
            port=int(os.environ.get("MCP_PORT", DEFAULT_PORT)),
            timeout_s=float(os.environ.get("MCP_API_TIMEOUT_S", DEFAULT_TIMEOUT_S)),
            allowed_hosts=_hosts(os.environ.get("MCP_ALLOWED_HOSTS", DEFAULT_ALLOWED_HOSTS)),
            service_key=(os.environ.get("ADIRESY_API_KEY") or "").strip() or None,
        )
