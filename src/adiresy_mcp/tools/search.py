"""Search (names, areas, businesses, codes) and an area explained."""

from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult
from pydantic import BaseModel, Field

from .. import config, validation
from ..common import (
    LEVEL_WORDS,
    READ_ONLY,
    Admin,
    admin,
    api_for,
    attribution,
    chain_text,
    code_url,
    metres,
    result,
)
from ..config import Settings

AREA_LEVELS = ("regions", "districts", "communes", "fokontany")


class Hit(BaseModel):
    kind: str = Field(description="business, place, area or code.")
    name: str
    detail: str | None = Field(None, description="Activity, or where it is.")
    lat: float | None = None
    lng: float | None = None
    distance_m: int | None = None
    code: str | None = None
    url: str | None = None
    level: str | None = Field(None, description="For an area: region … fokontany.")
    pcode: str | None = None


class Anchor(BaseModel):
    text: str
    relation: str | None = None
    landmark: str | None = Field(None, description="The landmark the results are around.")
    ambiguous: bool = False
    question_fr: str | None = None
    found: bool


class SearchResult(BaseModel):
    understood: str | None = Field(None, description="What was searched, in French.")
    anchor: Anchor | None = None
    hits: list[Hit]
    total: int


class AreaResult(BaseModel):
    level: str
    name: str
    pcode: str
    admin: Admin
    counts: dict[str, int] = Field(description="Units inside: fokontany, communes, districts.")
    buildings: int | None = None
    population: dict[str, int] | None = Field(None, description="{year, value}.")
    hazards: dict[str, Any] | None = Field(None, description="BNGRC flood and landslide (0 to 4).")
    roads: list[str] = Field(description="Road tiers present (Commune and Fokontany).")
    landmarks: list[dict[str, Any]] = Field(
        description="Most prominent landmarks, with code links."
    )
    attribution: list[str]


def _place_hit(r: dict, settings: Settings) -> Hit:
    where = ", ".join(x for x in (r.get("fokontany"), r.get("commune")) if x)
    code = r.get("address_code") or None
    return Hit(
        kind="business" if r.get("kind") == "listing" else "place",
        name=r["name"],
        detail=" · ".join(x for x in (r.get("activity_label"), where) if x) or None,
        lat=r.get("lat"),
        lng=r.get("lng"),
        distance_m=metres(r.get("distance_m")),
        code=code,
        url=code_url(settings, code) if code else None,
    )


def _autocomplete_hits(data: dict, settings: Settings) -> list[Hit]:
    hits: list[Hit] = []
    for row in data.get("addresses", []):
        hits.append(
            Hit(
                kind="code",
                name=row["code"],
                code=row["code"],
                url=code_url(settings, row["code"]),
                detail=", ".join(x for x in (row.get("fokontany"), row.get("commune")) if x)
                or None,
                lat=row.get("lat"),
                lng=row.get("lng"),
            )
        )
    for group in AREA_LEVELS:
        for row in data.get(group, []):
            level = row.get("type") or group.rstrip("s")
            centroid = row.get("centroid") or [None, None]
            hits.append(
                Hit(
                    kind="area",
                    name=row["name"],
                    level=level,
                    pcode=row.get("pcode"),
                    detail=", ".join(x for x in (row.get("commune"), row.get("district")) if x)
                    or None,
                    lat=centroid[1],
                    lng=centroid[0],
                )
            )
    for row in data.get("listings", []):
        code = row.get("address_code") or None
        hits.append(
            Hit(
                kind="business",
                name=row["name"],
                detail=row.get("activity_label") or None,
                lat=row.get("lat"),
                lng=row.get("lng"),
                code=code,
                url=code_url(settings, code) if code else None,
            )
        )
    for row in data.get("others", []):
        hits.append(
            Hit(
                kind="place",
                name=row["name"],
                detail=row.get("sublabel") or None,
                lat=row.get("lat"),
                lng=row.get("lng"),
            )
        )
    return hits


def _hit_line(h: Hit) -> str:
    bits = [f"{h.name}"]
    if h.kind == "area" and h.level:
        bits = [f"{LEVEL_WORDS.get(h.level, h.level)} {h.name} ({h.pcode})"]
    if h.detail:
        bits.append(h.detail)
    if h.distance_m is not None:
        bits.append(f"{h.distance_m} m")
    if h.url:
        bits.append(h.url)
    return " · ".join(bits)


def register(server: MCPServer, settings: Settings) -> None:
    @server.tool(
        title="Search Adiresy",
        annotations=READ_ONLY,
        description=(
            "Use this to look something up by name or kind: a business (« pharmacie », "
            "« Jumbo Score »), a kind of place in an area (« restaurant Antsirabe »), a kind "
            "of place near a landmark (« pharmacie près de l'église FJKM Ambohimanarina »), "
            "a Region, District, Commune or Fokontany, or the start of a code. For where "
            "someone lives or is, use find_landmark instead."
        ),
    )
    async def search(
        query: Annotated[str, Field(description="2 to 120 characters.")],
        ctx: Context,
        near_lat: Annotated[
            float | None, Field(description="Sort and filter near this point.")
        ] = None,
        near_lng: Annotated[float | None, Field(description="With near_lat.")] = None,
        limit: Annotated[int | None, Field(description="1 to 20, default 8.")] = None,
    ) -> Annotated[CallToolResult, SearchResult]:
        try:
            q = validation.query(query)
            near = validation.optional_point(near_lat, near_lng)
            n = validation.count(
                limit, config.DEFAULT_SEARCH_LIMIT, config.SEARCH_LIMIT_MAX, "limit"
            )
        except validation.InvalidInput as exc:
            raise ToolError(str(exc)) from None
        point = {"lat": near[0], "lng": near[1]} if near else {}
        async with api_for(ctx, settings) as api:
            places = await api.get("/search/places/", {"q": q, "page_size": n, **point})
            intent = places.get("intent")
            if intent:
                hits = [_place_hit(r, settings) for r in places.get("results", [])]
                total = places.get("total", len(hits))
            else:
                data = await api.get("/search/autocomplete/", {"q": q, **point})
                hits = _autocomplete_hits(data, settings)[:n]
                total = len(hits)
        a = places.get("anchor")
        out = SearchResult(
            understood=(intent or {}).get("label"),
            anchor=Anchor(
                text=a["text"],
                relation=a.get("relation"),
                landmark=(a.get("landmark") or {}).get("name"),
                ambiguous=bool(a.get("ambiguous")),
                question_fr=(a.get("question") or {}).get("text_fr"),
                found=a.get("landmark") is not None,
            )
            if a
            else None,
            hits=hits,
            total=total,
        )
        lines = []
        if out.anchor and not out.anchor.found:
            lines.append(
                f"No landmark « {out.anchor.text} » found: ask the person for another one nearby."
            )
        elif out.anchor:
            lines.append(f"Around {out.anchor.landmark}.")
            if out.anchor.ambiguous and out.anchor.question_fr:
                lines.append(
                    f"Several landmarks fit; check with the person: {out.anchor.question_fr}"
                )
        if out.understood:
            lines.append(f"{out.understood}: {out.total} found.")
        lines += [_hit_line(h) for h in out.hits] or ["Nothing found."]
        return result(out, "\n".join(lines))

    @server.tool(
        title="Explain an area",
        annotations=READ_ONLY,
        description=(
            "Use this to describe a Region, District, Commune or Fokontany by pcode: its "
            "chain, how many Fokontany, buildings and people (latest year), flood and "
            "landslide risk (BNGRC), the kinds of road in it and its best known landmarks. "
            "Get pcodes from search, find_landmark or adiresy://admin-hierarchy."
        ),
    )
    async def describe_area(
        area: Annotated[str, Field(description="A pcode like MG11101001.")],
        ctx: Context,
    ) -> Annotated[CallToolResult, AreaResult]:
        try:
            pcode = validation.pcode(area)
        except validation.InvalidInput as exc:
            raise ToolError(str(exc)) from None
        async with api_for(ctx, settings) as api:
            data = await api.get(f"/geo/areas/{pcode}/describe/")
        out = AreaResult(
            level=data["level"],
            name=data["name"],
            pcode=data["pcode"],
            admin=admin(data.get("admin")),
            counts=data.get("counts") or {},
            buildings=data.get("buildings"),
            population=data.get("population"),
            hazards=data.get("hazards"),
            roads=[r["label"] for r in data.get("roads", [])],
            landmarks=data.get("landmarks", []),
            attribution=attribution(data.get("attribution")),
        )
        lines = [
            f"{LEVEL_WORDS.get(out.level, out.level)} {out.name} ({out.pcode}). "
            f"{chain_text(out.admin)}."
        ]
        facts = []
        if out.buildings is not None:
            facts.append(f"{out.buildings} buildings")
        if out.population:
            facts.append(f"{out.population['value']} people ({out.population['year']})")
        facts += [f"{v} {k}" for k, v in out.counts.items() if k != out.level]
        if facts:
            lines.append(", ".join(facts) + ".")
        if out.roads:
            lines.append("Roads: " + ", ".join(out.roads) + ".")
        if out.landmarks:
            lines.append("Landmarks: " + ", ".join(lm["name"] for lm in out.landmarks) + ".")
        return result(out, "\n".join(lines))
