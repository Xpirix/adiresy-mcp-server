"""What every tool shares: the caller's key, the API client, the result
shape, and the output models for the admin chain, codes and landmarks."""

import httpx
from mcp.server.mcpserver import Context
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, Field

from .client import AdiresyClient, key_from_headers, missing_key_error
from .config import Settings

READ_ONLY = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False)
# Feedback writes a pending record for the team to review: not destructive,
# not idempotent (sending twice files twice).
WRITES = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False
)

# Tests swap in an httpx.MockTransport here; None means the network.
api_transport: httpx.AsyncBaseTransport | None = None

LEVEL_WORDS = {
    "region": "Region",
    "district": "District",
    "commune": "Commune",
    "fokontany": "Fokontany",
}


# ── Output models ────────────────────────────────────────────────────────────


class Unit(BaseModel):
    name: str
    pcode: str


class Admin(BaseModel):
    """Region > District > Commune > Fokontany, with pcodes."""

    region: Unit | None = None
    district: Unit | None = None
    commune: Unit | None = None
    fokontany: Unit | None = None
    boundary_version: str | None = Field(
        None, description="Which boundary set the chain comes from."
    )


class Code(BaseModel):
    code: str
    url: str = Field(description="Opens the building on the map, with « Itinéraire ».")
    distance_m: int | None = None
    is_verified: bool = False
    lat: float | None = None
    lng: float | None = None


class Landmark(BaseModel):
    name: str
    class_label: str | None = None
    distance_m: int
    bearing: str = Field(description="French compass word: nord, nord-est…")
    relation: str
    named: bool = Field(True, description="False: a place with no name, given by its kind.")


class Road(BaseModel):
    tier: str = Field(description="primary, secondary, tertiary or local.")
    label: str = Field(
        description="French label: Grand axe, Route de quartier, Voie locale, Petite rue."
    )
    name: str | None = None
    distance_m: int | None = None


class HazardLevel(BaseModel):
    level: int = Field(description="0 (none) to 4 (very high).")
    label_fr: str


class Hazards(BaseModel):
    flood: HazardLevel | None = None
    landslide: HazardLevel | None = None
    note_fr: str = Field(description="These are Fokontany-wide classes, not the building's.")
    source: str


# ── Builders from API rows ───────────────────────────────────────────────────


def metres(value) -> int | None:
    """Whole metres: the API measures to the footprint edge."""
    return None if value is None else int(round(value))


def admin(data: dict | None) -> Admin:
    data = data or {}
    return Admin(
        **{
            level: Unit(**data[level]) if data.get(level) else None
            for level in ("region", "district", "commune", "fokontany")
        },
        boundary_version=data.get("boundary_version"),
    )


def code_row(row: dict, settings: Settings) -> Code:
    return Code(
        code=row["code"],
        url=row.get("url") or code_url(settings, row["code"]),
        distance_m=metres(row.get("distance_m")),
        is_verified=bool(row.get("is_verified")),
        lat=row.get("lat"),
        lng=row.get("lng"),
    )


def landmarks(items: list[dict]) -> list[Landmark]:
    return [
        Landmark(
            name=i["name"],
            class_label=i.get("class_label"),
            distance_m=i["distance_m"],
            bearing=i["bearing"],
            relation=i["relation"],
            named=i.get("named", True),
        )
        for i in items
    ]


def road(data: dict | None) -> Road | None:
    if not data:
        return None
    return Road(
        tier=data["class"],
        label=data["label"],
        name=data.get("name"),
        distance_m=metres(data.get("distance_m")),
    )


def hazards(data: dict | None) -> Hazards | None:
    if not data or "note_fr" not in data:
        return None
    level = lambda v: HazardLevel(level=v["level"], label_fr=v["label_fr"]) if v else None  # noqa: E731
    return Hazards(
        flood=level(data.get("flood")),
        landslide=level(data.get("landslide")),
        note_fr=data["note_fr"],
        source=data.get("source") or "BNGRC",
    )


def attribution(value) -> list[str]:
    if not value:
        return []
    return [value] if isinstance(value, str) else list(value)


# ── Text helpers ─────────────────────────────────────────────────────────────


def chain_text(a: Admin) -> str:
    """« Fokontany X, Commune Y, District Z, Region W »."""
    parts = [
        f"{LEVEL_WORDS[level]} {unit.name}"
        for level, unit in (
            ("fokontany", a.fokontany),
            ("commune", a.commune),
            ("district", a.district),
            ("region", a.region),
        )
        if unit
    ]
    return ", ".join(parts)


def hazards_text(h: Hazards | None) -> str:
    if h is None:
        return ""
    bits = [
        f"{word} {v.label_fr} ({v.level}/4)"
        for word, v in (("flood", h.flood), ("landslide", h.landslide))
        if v
    ]
    return f"Fokontany risk (BNGRC): {', '.join(bits)}. Fokontany-wide, not this building."


# ── Calls ────────────────────────────────────────────────────────────────────


def result(model: BaseModel, text: str) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structured_content=model.model_dump(mode="json"),
    )


def code_url(settings: Settings, code: str) -> str:
    return f"{settings.site_url}/{code}"


def caller_key(ctx: Context, settings: Settings) -> str:
    """The caller's key from its request headers; over stdio, the server's
    own (`ADIRESY_API_KEY`)."""
    key = key_from_headers(ctx.headers) or settings.service_key
    if not key:
        raise missing_key_error(settings)
    return key


def api_for(ctx: Context, settings: Settings) -> AdiresyClient:
    return AdiresyClient(settings, caller_key(ctx, settings), transport=api_transport)


def api_with(key: str, settings: Settings) -> AdiresyClient:
    return AdiresyClient(settings, key, transport=api_transport)
