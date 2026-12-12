"""Codes and points: look a code up, say how to find it, ground a point."""

from typing import Annotated, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult
from pydantic import BaseModel, Field

from .. import validation
from ..common import (
    READ_ONLY,
    Admin,
    Code,
    Hazards,
    Landmark,
    Road,
    admin,
    api_for,
    attribution,
    chain_text,
    code_row,
    code_url,
    hazards,
    hazards_text,
    landmarks,
    result,
    road,
)
from ..config import Settings


class CodeResult(BaseModel):
    code: str
    url: str
    is_verified: bool
    lat: float | None
    lng: float | None
    admin: Admin
    sentence_fr: str | None = Field(
        None, description="How to find the building: Fokontany, landmark, kind of road."
    )
    landmarks: list[Landmark]
    road: Road | None = None
    hazards: Hazards | None = None
    attribution: list[str]


class SentenceResult(BaseModel):
    code: str
    url: str
    sentence: str
    lang: str
    draft: bool = Field(description="True for Malagasy: wording still to be checked.")
    relation: str | None = Field(None, description="opposite, next_to or distance.")
    admin: Admin
    attribution: list[str]


class PointResult(BaseModel):
    in_madagascar: bool
    admin: Admin
    codes: list[Code] = Field(description="Nearest buildings, the one containing the point first.")
    landmark_sentence: str | None = None
    landmarks: list[Landmark]
    road: Road | None = None
    hazards: Hazards | None = None
    attribution: list[str]


def register(server: MCPServer, settings: Settings, ui: dict | None = None) -> None:
    """`ui` binds the map tools to the widget (`_meta.ui`), when it is built."""

    @server.tool(
        meta=ui,
        title="Look up an Adiresy code",
        annotations=READ_ONLY,
        description=(
            "Use this when someone gives an Adiresy code (101-ARR6-50418) or an adiresy.mg "
            "link. Returns the building's Region > District > Commune > Fokontany with "
            "pcodes, whether it is verified, a sentence saying how to find it (Fokontany, "
            "landmark, kind of road), nearby landmarks and the Fokontany flood and "
            "landslide classes."
        ),
    )
    async def resolve_code(
        code: Annotated[str, Field(description="A code like 101-ARR6-50418, or its link.")],
        ctx: Context,
    ) -> Annotated[CallToolResult, CodeResult]:
        try:
            clean = validation.code(code)
        except validation.InvalidInput as exc:
            raise ToolError(str(exc)) from None
        async with api_for(ctx, settings) as api:
            data = await api.get(f"/addresses/{clean}/", {"include": "landmarks,context"})
        lm = data.get("landmarks") or {}
        context = data.get("context") or {}
        out = CodeResult(
            code=data["canonical_code"],
            url=code_url(settings, data["canonical_code"]),
            is_verified=bool(data.get("is_verified")),
            lat=data.get("latitude"),
            lng=data.get("longitude"),
            admin=admin(context.get("admin")),
            sentence_fr=context.get("sentence_fr") or lm.get("summary_fr") or None,
            landmarks=landmarks(lm.get("items", [])),
            road=road(context.get("road")),
            hazards=hazards(context.get("hazards")),
            attribution=attribution(context.get("attribution") or lm.get("attribution")),
        )
        if not context:  # the API could not build the context: the address stands
            out.admin = Admin(
                **{
                    level: {"name": data[f"{level}_name"], "pcode": ""}
                    for level in ("region", "district", "commune", "fokontany")
                    if data.get(f"{level}_name")
                }
            )
        lines = [f"{out.code}: {chain_text(out.admin)}. {out.url}"]
        if out.sentence_fr:
            lines.append(out.sentence_fr)
        if out.is_verified:
            lines.append("Verified address.")
        if out.hazards:
            lines.append(hazards_text(out.hazards))
        return result(out, "\n".join(lines))

    @server.tool(
        title="Say how to find a building",
        annotations=READ_ONLY,
        description=(
            "Use this to tell someone how to find a code in words: « Fokontany X, 70 m au "
            "nord du FJKM Y, sur une petite rue ». No street names (most streets have "
            "none). lang=mg gives a Malagasy draft that is still being checked: say so "
            "when you use it."
        ),
    )
    async def describe_address(
        code: Annotated[str, Field(description="A code like 101-ARR6-50418, or its link.")],
        ctx: Context,
        lang: Annotated[Literal["fr", "mg"], Field(description="fr (default) or mg.")] = "fr",
    ) -> Annotated[CallToolResult, SentenceResult]:
        try:
            clean = validation.code(code)
        except validation.InvalidInput as exc:
            raise ToolError(str(exc)) from None
        async with api_for(ctx, settings) as api:
            data = await api.get(f"/addresses/{clean}/describe/", {"lang": lang})
        out = SentenceResult(
            code=data["code"],
            url=data.get("url") or code_url(settings, data["code"]),
            sentence=data["sentence"],
            lang=data["lang"],
            draft=bool(data.get("draft")),
            relation=data.get("relation"),
            admin=admin(data.get("admin")),
            attribution=attribution(data.get("attribution")),
        )
        text = f"{out.sentence}\n{out.url}"
        if out.draft:
            text += "\n(Malagasy wording is a draft, still being checked.)"
        return result(out, text)

    @server.tool(
        meta=ui,
        title="Ground a point",
        annotations=READ_ONLY,
        description=(
            "Use this when you have coordinates (a shared pin, a phone location, a map "
            "tap): returns its Region > District > Commune > Fokontany with pcodes, the "
            "nearest building codes (the one containing the point first), landmarks around "
            "it, the kind of road and the Fokontany flood and landslide classes."
        ),
    )
    async def locate_point(
        lat: float, lng: float, ctx: Context
    ) -> Annotated[CallToolResult, PointResult]:
        try:
            point = validation.point(lat, lng)
        except validation.InvalidInput as exc:
            raise ToolError(str(exc)) from None
        async with api_for(ctx, settings) as api:
            data = await api.get("/locate/", {"lat": point[0], "lng": point[1]})
        lm = data.get("landmarks") or {}
        out = PointResult(
            in_madagascar=bool(data.get("in_madagascar")),
            admin=admin(data.get("admin")),
            codes=[code_row(c, settings) for c in data.get("codes", [])],
            landmark_sentence=lm.get("summary_fr") or None,
            landmarks=landmarks(lm.get("items", [])),
            road=road(data.get("road")),
            hazards=hazards(data.get("hazards")),
            attribution=attribution(data.get("attribution")),
        )
        if not out.in_madagascar:
            return result(out, "This point is outside Madagascar's Fokontany boundaries.")
        lines = [chain_text(out.admin)]
        if out.landmark_sentence:
            lines.append(out.landmark_sentence)
        if out.road:
            lines.append(f"Road: {out.road.label}.")
        if out.codes:
            lines.append(
                "Nearest codes: "
                + ", ".join(f"{c.code} ({c.distance_m} m) {c.url}" for c in out.codes)
            )
        if out.hazards:
            lines.append(hazards_text(out.hazards))
        return result(out, "\n".join(lines))
