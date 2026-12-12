"""Reference resources (spec E): the admin hierarchy, the code format with
Commune abbreviations per District, and the landmark classes, plus a
`read_resource` tool for clients that do not read resources.

Resources carry no caller headers, so they read with the server's own key
(`ADIRESY_API_KEY`) and keep the answer an hour; `read_resource` reads with
the caller's key. Both build the same text from the same API calls.
"""

import json
import time
from typing import Annotated

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ToolError
from mcp.types import CallToolResult, TextContent
from pydantic import Field

from . import config
from .client import AdiresyClient
from .common import READ_ONLY, api_for, api_with
from .config import Settings

HIERARCHY_URI = "adiresy://admin-hierarchy"
CODE_FORMAT_URI = "adiresy://code-format"
CLASSES_URI = "adiresy://landmark-classes"
DISTRICT_TEMPLATE = "adiresy://code-format/{district}"
MAX_PAGES = 20

CODE_FORMAT = """\
# Adiresy codes

A code names one building: `DDD-CCCC-NNNNN`, for example `101-ARR6-50418`.

- `DDD`: the District code, 3 digits (101 is Antananarivo-Renivohitra).
- `CCCC`: the Commune abbreviation, 3 to 5 letters or digits, unique inside
  its District (1ERA is the 1er Arrondissement of Antananarivo). Read
  `adiresy://code-format/{district}` for a District's abbreviations, with the
  District's pcode (MG11101) or its 3-digit code (101).
- `NNNNN`: the building's serial in that Commune, 5 digits.

Rules:

- A code never changes and a retired code is never given to another building.
- Every code has a page, `https://adiresy.mg/<code>`, which opens the building
  on a map and has an « Itinéraire » button. Share that link with the code.
- Codes come only from Adiresy. Never make one up or complete a partial one:
  look it up with resolve_code or search.
- A verified code was confirmed on the ground; the others come from satellite
  building footprints (Google Open Buildings).
"""

HIERARCHY_INTRO = (
    "Madagascar's admin units, largest first: Region > District > Commune > Fokontany. "
    "Write these words with a capital letter. Each unit has a pcode (MG + digits) "
    "that grows by level: Region MG11, District MG11101, Commune MG11101001, "
    "Fokontany MG11101001001. The 3-digit District code starts every Adiresy code. "
    "Fokontany are the smallest unit and the one people name; use search or "
    "find_landmark to find one, describe_area to explain any unit."
)

_cache: dict[str, tuple[float, str]] = {}


async def _all(api: AdiresyClient, path: str, params: dict | None = None) -> list[dict]:
    """Every row of a paginated geo list."""
    rows: list[dict] = []
    page = 1
    while page <= MAX_PAGES:
        data = await api.get(path, {**(params or {}), "page": page})
        rows += data.get("results", []) if isinstance(data, dict) else data
        if not isinstance(data, dict) or not data.get("next"):
            break
        page += 1
    return rows


async def hierarchy(api: AdiresyClient) -> str:
    regions = await _all(api, "/geo/regions/")
    districts = await _all(api, "/geo/districts/")
    by_region: dict[str, list[dict]] = {}
    for d in districts:
        by_region.setdefault(d.get("region_pcode") or "", []).append(
            {"name": d["name"], "pcode": d["pcode"], "code": d.get("short_code")}
        )
    body = {
        "levels": ["Region", "District", "Commune", "Fokontany"],
        "about": HIERARCHY_INTRO,
        "regions": [
            {
                "name": r["name"],
                "pcode": r["pcode"],
                "districts": sorted(by_region.get(r["pcode"], []), key=lambda d: d["pcode"]),
            }
            for r in sorted(regions, key=lambda r: r["pcode"])
        ],
    }
    return json.dumps(body, ensure_ascii=False, indent=1)


async def district_communes(api: AdiresyClient, district: str) -> str:
    wanted = district.strip().upper()
    if wanted.isdigit():
        found = [d for d in await _all(api, "/geo/districts/") if d.get("short_code") == wanted]
        if not found:
            raise ToolError(f"No District has the code {wanted}.")
        wanted = found[0]["pcode"]
    communes = await _all(api, "/geo/communes/", {"district": wanted})
    if not communes:
        raise ToolError(f"No District {wanted}, or it has no Communes.")
    rows = sorted(
        (
            {"abbreviation": c.get("short_code"), "name": c["name"], "pcode": c["pcode"]}
            for c in communes
        ),
        key=lambda c: c["pcode"],
    )
    return json.dumps({"district": wanted, "communes": rows}, ensure_ascii=False, indent=1)


async def classes(api: AdiresyClient) -> str:
    rows = await api.get("/landmarks/classes/")
    return json.dumps(
        {"about": "Kinds of landmark Adiresy uses; class_key for send_feedback.", "classes": rows},
        ensure_ascii=False,
        indent=1,
    )


async def read(uri: str, api: AdiresyClient) -> str:
    """The text of a resource URI."""
    if uri == CODE_FORMAT_URI:
        return CODE_FORMAT
    if uri == HIERARCHY_URI:
        return await hierarchy(api)
    if uri == CLASSES_URI:
        return await classes(api)
    prefix = CODE_FORMAT_URI + "/"
    if uri.startswith(prefix) and uri[len(prefix) :]:
        return await district_communes(api, uri[len(prefix) :])
    raise ToolError(
        f"Unknown resource. Known: {CODE_FORMAT_URI}, {HIERARCHY_URI}, {CLASSES_URI}, "
        f"{DISTRICT_TEMPLATE}."
    )


async def cached(uri: str, settings: Settings, api: AdiresyClient | None = None) -> str:
    hit = _cache.get(uri)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    if api is None:
        if not settings.service_key:
            raise ToolError(
                "This server has no key of its own for resources: call the read_resource "
                "tool with this URI instead."
            )
        async with api_with(settings.service_key, settings) as own:
            text = await read(uri, own)
    else:
        text = await read(uri, api)
    _cache[uri] = (time.monotonic() + config.RESOURCE_TTL_S, text)
    return text


async def for_resource(uri: str, settings: Settings) -> str:
    """A resource read: the SDK only relays the message of a ResourceError."""
    try:
        return await cached(uri, settings)
    except ToolError as exc:
        raise ResourceError(str(exc)) from None


def register(server: MCPServer, settings: Settings) -> None:
    @server.resource(CODE_FORMAT_URI, title="Adiresy code format", mime_type="text/markdown")
    def code_format() -> str:
        return CODE_FORMAT

    @server.resource(HIERARCHY_URI, title="Regions and Districts", mime_type="application/json")
    async def admin_hierarchy() -> str:
        return await for_resource(HIERARCHY_URI, settings)

    @server.resource(CLASSES_URI, title="Landmark classes", mime_type="application/json")
    async def landmark_classes() -> str:
        return await for_resource(CLASSES_URI, settings)

    @server.resource(
        DISTRICT_TEMPLATE, title="Commune abbreviations of a District", mime_type="application/json"
    )
    async def district_code_format(district: str) -> str:
        return await for_resource(f"{CODE_FORMAT_URI}/{district.upper()}", settings)

    @server.tool(
        title="Read an Adiresy reference",
        annotations=READ_ONLY,
        description=(
            "For clients that cannot read MCP resources: returns the text of "
            f"{CODE_FORMAT_URI} (code format and rules), {HIERARCHY_URI} (Regions and "
            f"Districts with pcodes), {CLASSES_URI} (landmark kinds) or "
            f"{DISTRICT_TEMPLATE} (Commune abbreviations, by District pcode or 3-digit code)."
        ),
    )
    async def read_resource(
        uri: Annotated[str, Field(description="One of the adiresy:// URIs.")],
        ctx: Context,
    ) -> CallToolResult:
        uri = uri.strip()
        if uri.startswith(CODE_FORMAT_URI + "/"):
            uri = uri[: len(CODE_FORMAT_URI) + 1] + uri[len(CODE_FORMAT_URI) + 1 :].upper()
        if uri == CODE_FORMAT_URI:
            return CallToolResult(content=[TextContent(type="text", text=CODE_FORMAT)])
        async with api_for(ctx, settings) as api:
            text = await cached(uri, settings, api)
        return CallToolResult(content=[TextContent(type="text", text=text)])
