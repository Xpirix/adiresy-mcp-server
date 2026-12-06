"""The four tools (spec E). Each one validates its input, makes one API call
with the caller's key (plus up to three Commune/Fokontany/District lookups
when `area` is a name), and returns structured content with a short text
block for clients that only read text. Every code comes with its link."""

import json
import unicodedata
from typing import Annotated
from urllib.parse import quote

import httpx
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, Field

from . import config, validation
from .client import AdiresyClient, key_from_headers, missing_key_error
from .config import Settings

INSTRUCTIONS = (
    "Adiresy gives every building in Madagascar a code like 101-ARR6-50418: District "
    "code, Commune abbreviation, building serial. Places are organised as Region, "
    "District, Commune, Fokontany; write these words with a capital letter. Never "
    "invent a code: only use codes returned by these tools. When you give an address, "
    "share its adiresy.mg link, which opens the building on a map and has an "
    "« Itinéraire » button. Landmark names come partly from OpenStreetMap "
    "contributors. When a description is ambiguous, ask the person before choosing."
)

READ_ONLY = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False)

# Tests swap in an httpx.MockTransport here; None means the network.
api_transport: httpx.AsyncBaseTransport | None = None

AREA_LEVELS = (("commune", "communes"), ("fokontany", "fokontany"), ("district", "districts"))
AREA_PARENT = {"commune": "district_name", "fokontany": "commune_name", "district": "region_name"}
LEVEL_WORDS = {"commune": "Commune", "fokontany": "Fokontany", "district": "District"}


# ── Output models (the tools' output schemas) ────────────────────────────────


class Area(BaseModel):
    level: str = Field(description="fokontany, commune or place")
    name: str
    pcode: str | None = None


class Code(BaseModel):
    code: str
    url: str = Field(description="Opens the building on the map, with « Itinéraire ».")
    distance_m: int | None = None
    is_verified: bool = False


class Candidate(BaseModel):
    name: str
    class_label: str | None = Field(None, description="Kind of place, in French.")
    confidence: float = Field(description="0 to 1.")
    lat: float
    lng: float
    matched_alias: str | None = Field(None, description="The local name that matched, if any.")
    areas: list[Area]
    codes: list[Code]
    map_url: str = Field(
        description="Map around this place where the person taps their own building."
    )


class Interpreted(BaseModel):
    place_text: str
    relation: str | None = Field(None, description="near, next_to, opposite, behind…")
    area: Area | None = None


class FindPlaceResult(BaseModel):
    ambiguous: bool = Field(description="True: ask which candidate the person means.")
    interpreted: Interpreted
    candidates: list[Candidate]
    hint: str | None = Field(None, description="add_area or rephrase when nothing matched.")
    attribution: str


class NearbyCode(Code):
    fokontany: str | None = None
    commune: str | None = None


class AddressesNearResult(BaseModel):
    codes: list[NearbyCode]


class Landmark(BaseModel):
    name: str
    class_label: str | None = None
    distance_m: int
    bearing: str = Field(description="French compass word: nord, nord-est…")
    relation: str


class AddressResult(BaseModel):
    code: str
    url: str
    is_verified: bool
    lat: float | None
    lng: float | None
    region: str | None
    district: str | None
    commune: str | None
    fokontany: str | None
    landmark_sentence: str | None = Field(
        None, description="French sentence locating the building by nearby landmarks."
    )
    landmarks: list[Landmark]
    attribution: str | None = None


class DescribeResult(BaseModel):
    summary_fr: str
    landmarks: list[Landmark]
    areas: list[Area]
    attribution: str


# ── Helpers ──────────────────────────────────────────────────────────────────


def fold(text: str) -> str:
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(text.lower().replace("-", " ").replace("'", " ").split())


def metres(value) -> int | None:
    """Whole metres: the reverse endpoint measures to the footprint edge."""
    return None if value is None else int(round(value))


def result(model: BaseModel, text: str) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structuredContent=model.model_dump(mode="json"),
    )


def map_url(settings: Settings, lat: float, lng: float, name: str) -> str:
    return f"{settings.site_url}/map?near={lat},{lng}&name={quote(name)}"


def code_url(settings: Settings, code: str) -> str:
    return f"{settings.site_url}/{code}"


def _key(ctx: Context, settings: Settings) -> str:
    request = getattr(ctx.request_context, "request", None)
    key = key_from_headers(getattr(request, "headers", None))
    if not key:
        raise missing_key_error(settings)
    return key


async def resolve_area(api: AdiresyClient, area: str) -> str:
    """The `within` the resolver gets: always a strict filter.

    A pcode, or the pcode of the one unit with that exact name. A name no
    unit has exactly (« Antananarivo », « Tana ») goes to the API as is: it
    reads town names as their Districts, and refuses an unknown one. Several
    units with that name are a tool error listing them, so the model can ask.
    """
    if validation.is_pcode(area):
        return area.upper()
    wanted = fold(area)
    exact: list[dict] = []
    for level, path in AREA_LEVELS:
        page = await api.get(f"/geo/{path}/", {"search": area, "page_size": 20})
        for row in (page or {}).get("results", []):
            if fold(row.get("name", "")) == wanted:
                exact.append({"level": level, **row})
    if len(exact) == 1:
        return exact[0]["pcode"]
    if len(exact) > 1:
        shown = exact[: config.AREA_CHOICES_SHOWN]
        listed = "; ".join(
            f"{LEVEL_WORDS[u['level']]} {u['name']} ({u.get(AREA_PARENT[u['level']]) or '?'}, "
            f"pcode {u['pcode']})"
            for u in shown
        )
        more = f" and {len(exact) - len(shown)} more" if len(exact) > len(shown) else ""
        raise ToolError(
            f"Several places are named « {area} »: {listed}{more}. Ask the person which one, "
            "then pass its pcode as area."
        )
    return area


def _landmarks(items: list[dict]) -> list[Landmark]:
    return [
        Landmark(
            name=i["name"], class_label=i.get("class_label"), distance_m=i["distance_m"],
            bearing=i["bearing"], relation=i["relation"],
        )
        for i in items
    ]


def _find_place_text(out: FindPlaceResult) -> str:
    if not out.candidates:
        if out.hint == "add_area":
            return "No place found. Ask for the Fokontany, Commune or town and try again."
        return "No place found. Ask the person to describe it with another landmark."
    lines = []
    if out.ambiguous:
        lines.append("Ambiguous: ask the person which of these they mean before going on.")
    for n, c in enumerate(out.candidates, 1):
        where = ", ".join(
            f"{LEVEL_WORDS.get(a.level, a.level.capitalize())} {a.name}" for a in c.areas
        )
        codes = ", ".join(f"{k.code} ({k.distance_m} m) {k.url}" for k in c.codes) or "none"
        kind = f"{c.class_label}, " if c.class_label else ""
        lines.append(
            f"{n}. {c.name} ({kind}{where}), confidence {c.confidence:.2f}. Codes nearby: {codes}. "
            f"Map to pick the building: {c.map_url}"
        )
    lines.append(out.attribution)
    return "\n".join(lines)


# ── Server ───────────────────────────────────────────────────────────────────


def build_server(settings: Settings | None = None) -> FastMCP:
    settings = settings or Settings.from_env()
    server = FastMCP(
        "Adiresy",
        instructions=INSTRUCTIONS,
        website_url=settings.site_url,
        host=settings.host,
        port=settings.port,
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=settings.allowed_hosts,
            allowed_origins=[settings.site_url],
        ),
    )

    def client(ctx: Context) -> AdiresyClient:
        return AdiresyClient(settings, _key(ctx, settings), transport=api_transport)

    @server.tool(
        title="Find a place described in words",
        annotations=READ_ONLY,
        description=(
            "Use this when someone describes a place in words: a landmark, a business "
            "name, a market, a school, a church, with or without « près de » or "
            "« akaikin'ny ». Returns ranked candidates with codes nearby. If `ambiguous` "
            "is true, ask the person which candidate they mean before giving an address."
        ),
    )
    async def find_place(
        query: Annotated[str, Field(description="The place description, 2 to 120 characters.")],
        ctx: Context,
        area: Annotated[
            str | None,
            Field(description=(
                "Only places inside this area: a town (Antananarivo, Toamasina…), a "
                "Commune, Fokontany or District name, or a pcode (MG…)."
            )),
        ] = None,
        near_lat: Annotated[
            float | None, Field(description="Favour places near this point.")
        ] = None,
        near_lng: Annotated[float | None, Field(description="With near_lat.")] = None,
        max_candidates: Annotated[int | None, Field(description="1 to 10, default 5.")] = None,
    ) -> Annotated[CallToolResult, FindPlaceResult]:
        try:
            q = validation.query(query)
            area_text = validation.area(area)
            near = validation.optional_point(near_lat, near_lng)
            n = validation.count(
                max_candidates, config.DEFAULT_CANDIDATES, config.MAX_CANDIDATES, "max_candidates"
            )
        except validation.InvalidInput as exc:
            raise ToolError(str(exc)) from None
        async with client(ctx) as api:
            within = await resolve_area(api, area_text) if area_text else None
            data = await api.get("/landmarks/resolve/", {
                "q": q, "within": within, "candidates": n,
                "near": f"{near[0]},{near[1]}" if near else None,
            })
        interpreted = data.get("interpreted") or {}
        area_in = interpreted.get("area")
        out = FindPlaceResult(
            ambiguous=bool(data.get("ambiguous")),
            interpreted=Interpreted(
                place_text=interpreted.get("place_text") or "",
                relation=interpreted.get("relation"),
                area=Area(**{k: area_in.get(k) for k in ("level", "name", "pcode")})
                if area_in else None,
            ),
            candidates=[
                Candidate(
                    name=c["name"], class_label=c.get("class_label"), confidence=c["confidence"],
                    lat=c["lat"], lng=c["lng"], matched_alias=c.get("matched_alias"),
                    areas=[Area(**a) for a in c.get("areas", [])],
                    codes=[
                        Code(
                            code=k["code"], url=k.get("url") or code_url(settings, k["code"]),
                            distance_m=metres(k.get("distance_m")),
                            is_verified=bool(k.get("is_verified")),
                        )
                        for k in c.get("codes", [])
                    ],
                    map_url=map_url(settings, c["lat"], c["lng"], c["name"]),
                )
                for c in data.get("candidates", [])
            ],
            hint=data.get("hint"),
            attribution=data.get("attribution") or "",
        )
        return result(out, _find_place_text(out))

    @server.tool(
        title="Building codes around a point",
        annotations=READ_ONLY,
        description=(
            "Use this when you already have coordinates (from `find_place`, a shared pin, "
            "or a point you moved by a known distance) and need the building codes around "
            "them."
        ),
    )
    async def addresses_near(
        lat: float,
        lng: float,
        ctx: Context,
        radius_m: Annotated[int | None, Field(description="Max 500, default 150.")] = None,
        limit: Annotated[int | None, Field(description="Max 20, default 5.")] = None,
    ) -> Annotated[CallToolResult, AddressesNearResult]:
        try:
            point = validation.point(lat, lng)
            radius = validation.radius(radius_m)
            n = validation.count(limit, config.DEFAULT_LIMIT, config.LIMIT_MAX, "limit")
        except validation.InvalidInput as exc:
            raise ToolError(str(exc)) from None
        async with client(ctx) as api:
            # 404: no building within the radius, an empty list.
            data = await api.get(
                "/addresses/reverse/",
                {"lat": point[0], "lng": point[1], "radius": radius, "limit": n},
                allow_missing=True,
            )
        rows = (data.get("candidates") or [data]) if data else []
        out = AddressesNearResult(codes=[
            NearbyCode(
                code=r["canonical_code"], url=code_url(settings, r["canonical_code"]),
                distance_m=metres(r.get("distance_m")), is_verified=bool(r.get("is_verified")),
                fokontany=r.get("fokontany_name"), commune=r.get("commune_name"),
            )
            for r in rows[:n]
        ])
        if not out.codes:
            text = f"No building within {radius} m of this point."
        else:
            text = "\n".join(
                f"{c.code} ({c.distance_m} m, Fokontany {c.fokontany}) {c.url}" for c in out.codes
            )
        return result(out, text)

    @server.tool(
        title="Look up an Adiresy code",
        annotations=READ_ONLY,
        description=(
            "Use this when someone gives an Adiresy code or link. Returns the building, "
            "Region to Fokontany chain, verified status and the landmark sentence."
        ),
    )
    async def get_address(
        code: Annotated[str, Field(description="A code like 101-ARR6-50418, or its link.")],
        ctx: Context,
    ) -> Annotated[CallToolResult, AddressResult]:
        try:
            clean = validation.code(code)
        except validation.InvalidInput as exc:
            raise ToolError(str(exc)) from None
        async with client(ctx) as api:
            data = await api.get(f"/addresses/{clean}/", {"include": "landmarks"})
        lm = data.get("landmarks") or {}
        out = AddressResult(
            code=data["canonical_code"], url=code_url(settings, data["canonical_code"]),
            is_verified=bool(data.get("is_verified")),
            lat=data.get("latitude"), lng=data.get("longitude"),
            region=data.get("region_name"), district=data.get("district_name"),
            commune=data.get("commune_name"), fokontany=data.get("fokontany_name"),
            landmark_sentence=lm.get("summary_fr") or None,
            landmarks=_landmarks(lm.get("items", [])),
            attribution=lm.get("attribution") or None,
        )
        chain = ", ".join(
            f"{word} {value}" for word, value in (
                ("Fokontany", out.fokontany), ("Commune", out.commune),
                ("District", out.district), ("Region", out.region),
            ) if value
        )
        text = f"{out.code}: {chain}. {out.url}"
        if out.landmark_sentence:
            text += f"\n{out.landmark_sentence}"
        if out.is_verified:
            text += "\nVerified address."
        return result(out, text)

    @server.tool(
        title="Describe a point in words",
        annotations=READ_ONLY,
        description=(
            "Use this to explain where a point is in words people use: nearby landmarks "
            "with distance and direction, Fokontany and Commune."
        ),
    )
    async def describe_location(
        lat: float, lng: float, ctx: Context,
    ) -> Annotated[CallToolResult, DescribeResult]:
        try:
            point = validation.point(lat, lng)
        except validation.InvalidInput as exc:
            raise ToolError(str(exc)) from None
        async with client(ctx) as api:
            data = await api.get("/landmarks/describe/", {"lat": point[0], "lng": point[1]})
        out = DescribeResult(
            summary_fr=data.get("summary_fr") or "",
            landmarks=_landmarks(data.get("items", [])),
            areas=[Area(**{k: a.get(k) for k in ("level", "name", "pcode")})
                   for a in data.get("areas", [])],
            attribution=data.get("attribution") or "",
        )
        return result(out, out.summary_fr or json.dumps(out.model_dump(), ensure_ascii=False))

    return server

