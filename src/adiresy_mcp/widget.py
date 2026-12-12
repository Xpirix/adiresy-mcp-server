"""The map shown inside MCP Apps hosts (`ui://adiresy/map`, spec E).

resolve_code, locate_point, find_landmark and zone_around carry
`_meta.ui.resourceUri`: a host that supports MCP Apps draws their answer on
this map; every other client reads the same text and links as before. The
map asks for what its tools leave out through two tools only it can call:
`pick_building` (the person taps their building) and `map_shapes` (the
Fokontany outline and a building's footprint).

The HTML is built by mcp/widget. Basemap tiles come through the site's
/api/basemap proxy, which keeps the MapTiler key off the page; everything
else arrives through tool calls, so the page needs no other domain. A host
whose sandbox cannot load the site (Claude keeps the page off localhost, and
a host may drop a domain from the CSP) gets the tiles through `map_tile`.
"""

import base64
import logging
from collections import OrderedDict
from typing import Annotated, Any

import httpx
from mcp.server.apps import Apps, ResourceCsp, ResourcePermissions
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, ImageContent
from pydantic import BaseModel, Field

from . import common, validation
from .common import READ_ONLY, Admin, admin, api_for, code_url, result
from .config import Settings

logger = logging.getLogger(__name__)

MAP_URI = "ui://adiresy/map"
SITE_PLACEHOLDER = "__ADIRESY_SITE__"
# The tap lands on or next to a footprint: further than this is a miss.
PICK_RADIUS_M = 30
# Tiles sent through map_tile: the deepest zoom the site serves, and how many
# recent tiles this process keeps (about 30 KB each).
TILE_MAX_ZOOM = 19
TILE_CACHE_SIZE = 512
TILE_THEMES = ("light", "dark")

_tiles: OrderedDict[tuple, tuple[str, str]] = OrderedDict()


async def _tile(settings: Settings, theme: str, z: int, x: int, y: int) -> tuple[str, str]:
    """A basemap tile from the site's proxy, as base64 and its MIME type."""
    if theme not in TILE_THEMES or not 0 <= z <= TILE_MAX_ZOOM:
        raise ToolError("No such tile.")
    if not (0 <= x < 2**z and 0 <= y < 2**z):
        raise ToolError("No such tile.")
    key = (settings.site_url, theme, z, x, y)
    if key in _tiles:
        _tiles.move_to_end(key)
        return _tiles[key]
    url = f"{settings.site_url}/api/basemap/{theme}/{z}/{x}/{y}"
    try:
        async with httpx.AsyncClient(transport=common.api_transport, timeout=10) as http:
            response = await http.get(url)
    except httpx.HTTPError:
        raise ToolError("The basemap is unavailable.") from None
    mime = response.headers.get("content-type", "").split(";")[0]
    if response.status_code != 200 or not mime.startswith("image/"):
        raise ToolError("The basemap is unavailable.")
    _tiles[key] = (base64.b64encode(response.content).decode(), mime)
    if len(_tiles) > TILE_CACHE_SIZE:
        _tiles.popitem(last=False)
    return _tiles[key]


class Picked(BaseModel):
    code: str | None = Field(None, description="None: no building under the tap.")
    url: str | None = None
    lat: float | None = None
    lng: float | None = None
    inside: bool = False
    is_verified: bool = False
    fokontany: str | None = None
    footprint: dict[str, Any] | None = Field(None, description="GeoJSON polygon.")


class Shapes(BaseModel):
    footprint: dict[str, Any] | None = Field(None, description="The building, GeoJSON.")
    outline: dict[str, Any] | None = Field(None, description="The Fokontany, GeoJSON.")
    admin: Admin | None = None


def widget_html(settings: Settings) -> str | None:
    """The built page with the site URL filled in, or None before a build."""
    path = settings.widget_path
    if path is None or not path.is_file():
        logger.warning("Map widget not built (%s): tools answer without a map.", path)
        return None
    return path.read_text(encoding="utf-8").replace(SITE_PLACEHOLDER, settings.site_url)


def build_apps(settings: Settings) -> Apps | None:
    html = widget_html(settings)
    if html is None:
        return None
    apps = Apps()
    apps.add_html_resource(
        MAP_URI,
        html,
        name="adiresy-map",
        title="Carte Adiresy",
        description="The building, landmarks or zone on a map; the person taps their building.",
        csp=ResourceCsp(resource_domains=[settings.site_url]),
        permissions=ResourcePermissions(geolocation={}),
        prefers_border=True,
    )

    @apps.tool(
        resource_uri=MAP_URI,
        visibility=["app"],
        name="pick_building",
        title="The building under a tap",
        annotations=READ_ONLY,
        description="For the map: the code of the building at a tapped point, with its outline.",
    )
    async def pick_building(
        lat: float, lng: float, ctx: Context
    ) -> Annotated[CallToolResult, Picked]:
        try:
            point = validation.point(lat, lng)
        except validation.InvalidInput as exc:
            raise ToolError(str(exc)) from None
        async with api_for(ctx, settings) as api:
            data = await api.get(
                "/addresses/reverse/",
                {"lat": point[0], "lng": point[1], "radius": PICK_RADIUS_M, "include": "footprint"},
                allow_missing=True,
            )
        if not data:
            return result(Picked(), "No building here.")
        out = Picked(
            code=data["canonical_code"],
            url=code_url(settings, data["canonical_code"]),
            lat=data.get("latitude"),
            lng=data.get("longitude"),
            inside=data.get("match") == "inside",
            is_verified=bool(data.get("is_verified")),
            fokontany=data.get("fokontany_name"),
            footprint=data.get("footprint"),
        )
        return result(out, f"{out.code}: {out.url}")

    @apps.tool(
        resource_uri=MAP_URI,
        visibility=["app"],
        name="map_shapes",
        title="Outlines for the map",
        annotations=READ_ONLY,
        description="For the map: a building's footprint and its Fokontany outline.",
    )
    async def map_shapes(
        ctx: Context, code: str | None = None, fokontany: str | None = None
    ) -> Annotated[CallToolResult, Shapes]:
        try:
            clean_code = validation.code(code) if code else None
            pcode = validation.pcode(fokontany) if fokontany else None
        except validation.InvalidInput as exc:
            raise ToolError(str(exc)) from None
        out = Shapes()
        async with api_for(ctx, settings) as api:
            if clean_code:
                data = (
                    await api.get(
                        f"/addresses/{clean_code}/",
                        {"include": "footprint,context"},
                        allow_missing=True,
                    )
                    or {}
                )
                out.footprint = data.get("footprint")
                context = data.get("context") or {}
                if context.get("admin"):
                    out.admin = admin(context["admin"])
                    if not pcode and out.admin.fokontany:
                        pcode = out.admin.fokontany.pcode
            if pcode:
                out.outline = await api.get(f"/geo/fokontany/{pcode}/geometry/", allow_missing=True)
        return result(out, "Shapes for the map.")

    @apps.tool(
        resource_uri=MAP_URI,
        visibility=["app"],
        name="map_tile",
        title="A basemap tile",
        annotations=READ_ONLY,
        description="For the map: one basemap tile, when the page cannot load the tile URL.",
    )
    async def map_tile(theme: str, z: int, x: int, y: int) -> CallToolResult:
        data, mime = await _tile(settings, theme, z, x, y)
        return CallToolResult(content=[ImageContent(type="image", data=data, mimeType=mime)])

    return apps


def ui_meta(apps: Apps | None) -> dict | None:
    """`_meta` for the tools the map draws, when the map is there."""
    return {"ui": {"resourceUri": MAP_URI}} if apps else None
