"""Landmarks: from words to a landmark, from a landmark to a zone where the
person picks the building, and feedback that feeds the alias flow."""

import json
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult
from pydantic import BaseModel, Field

from .. import config, validation
from ..common import (
    LEVEL_WORDS,
    READ_ONLY,
    WRITES,
    Admin,
    Code,
    Unit,
    admin,
    api_for,
    attribution,
    chain_text,
    code_row,
    result,
)
from ..config import Settings

RELATIONS = (
    "next_to",
    "near",
    "opposite",
    "in_front",
    "behind",
    "after",
    "before",
    "towards",
    "between",
    "left_of",
    "right_of",
    "crossroads",
    "offset",
)


class Area(BaseModel):
    level: str = Field(description="fokontany, commune, district or region.")
    name: str
    pcode: str | None = None


class AreaCandidate(BaseModel):
    level: str
    name: str
    pcodes: list[str]
    commune: Unit | None = Field(None, description="For a Fokontany: the Commune it is in.")


class Candidate(BaseModel):
    name: str
    ref_id: str | None = Field(
        None, description="Reference for the route tools (osm:N123, landmark:…, listing:…)."
    )
    class_label: str | None = Field(None, description="Kind of place, in French.")
    confidence: float = Field(description="0 to 1.")
    lat: float
    lng: float
    matched_alias: str | None = Field(None, description="The local name that matched, if any.")
    admin: Admin
    codes: list[Code]
    pick_url: str = Field(description="Page where the person taps their own building near here.")


class QuestionOption(BaseModel):
    candidate: int
    name: str
    hint_fr: str


class Question(BaseModel):
    text_fr: str
    text_mg: str = Field(description="Malagasy draft, still being checked.")
    options: list[QuestionOption]


class Travel(BaseModel):
    minutes: int
    profile: str = Field(description="foot or car.")
    profile_assumed: bool = Field(description="True: the words did not say how; foot assumed.")


class ClausePlace(BaseModel):
    text: str = Field(description="The words of the clause.")
    found: bool
    name: str | None = None
    lat: float | None = None
    lng: float | None = None


class ZoneParams(BaseModel):
    """Pass these to zone_around with the chosen landmark's lat and lng."""

    relation: str | None = None
    distance_m: int | None = None
    minutes: int | None = None
    profile: str | None = None
    coming_from: str | None = Field(None, description="lat,lng of where the person comes from.")
    heading_to: str | None = Field(None, description="lat,lng of where they head.")


class Interpreted(BaseModel):
    place_text: str
    relation: str | None = Field(None, description="near, next_to, opposite, behind, after…")
    stated_distance_m: int | None = None
    relation_distance_m: int | None = Field(
        None, description="How far that relation usually means: the zone radius to use."
    )
    area: Area | None = None
    area_candidates: list[AreaCandidate] = Field(
        description="Every area the words may name: ask which one when there are several."
    )
    found_in_area: bool = Field(
        description="False: nothing by that name in the area given; the candidates are elsewhere."
    )
    travel: Travel | None = Field(None, description="« à 5 minutes à pied de »: the time stated.")
    coming_from: ClausePlace | None = Field(
        None, description="« en venant de … »: where the person comes from."
    )
    heading_to: ClausePlace | None = Field(
        None, description="« … en direction de … » after the landmark: where they head."
    )
    zone_params: ZoneParams = Field(
        default_factory=ZoneParams, description="Pass these to zone_around."
    )


class FindLandmarkResult(BaseModel):
    ambiguous: bool = Field(description="True: ask which candidate, using `question`.")
    interpreted: Interpreted
    candidates: list[Candidate]
    question: Question | None = None
    hint: str | None = Field(None, description="add_area, rephrase or not_in_area.")
    attribution: str


class ZoneResult(BaseModel):
    kind: str = Field(
        "circle",
        description="circle (around the landmark), stretch (the road the direction names) or "
        "ring (the places the travel time names).",
    )
    lat: float
    lng: float
    radius_m: int
    relation: str | None = None
    minutes: int | None = None
    profile: str | None = None
    length_m: int | None = Field(None, description="For a stretch: the length of road kept.")
    shape: dict[str, Any] | None = Field(None, description="GeoJSON of a stretch or ring.")
    hint: str | None = Field(
        None,
        description="add_origin (« après X » needs where the person comes from), "
        "routing_unavailable (a circle instead) or no_place_at_that_time.",
    )
    admin: Admin
    buildings_in_zone: int
    codes: list[Code]
    verified_codes: list[str]
    truncated: bool = Field(description="True: more buildings than codes listed.")
    pick_url: str = Field(description="Send this to the person: they tap their own building.")
    attribution: list[str]


class FeedbackResult(BaseModel):
    kind: str
    id: str
    status: str
    message_fr: str


def _find_text(out: FindLandmarkResult) -> str:
    lines = []
    shown = [a for a in out.interpreted.area_candidates]
    if len(shown) > 1:
        lines.append(
            "Several areas have this name: "
            + "; ".join(
                f"{LEVEL_WORDS.get(a.level, a.level)} {a.name}"
                + (f" (Commune {a.commune.name})" if a.commune else "")
                for a in shown
            )
            + ". Ask which one if it matters."
        )
    if out.hint == "not_in_area":
        area = out.interpreted.area
        where = f" in {LEVEL_WORDS.get(area.level, area.level)} {area.name}" if area else ""
        lines.append(
            f"Nothing called « {out.interpreted.place_text} » was found{where}. Ask the "
            "person for another landmark nearby (a market, a school, a church, a "
            "pharmacy) or for their Fokontany."
        )
        return "\n".join(lines)
    if not out.candidates:
        if out.hint == "add_area":
            lines.append("No place found. Ask for the Fokontany, Commune or town and try again.")
        else:
            lines.append("No place found. Ask the person to describe it with another landmark.")
        return "\n".join(lines)
    if out.question:
        lines.append(f"Ambiguous. Ask the person: {out.question.text_fr}")
    i = out.interpreted
    if i.travel:
        how = (
            "on foot (assumed)"
            if i.travel.profile_assumed
            else ("on foot" if i.travel.profile == "foot" else "by car")
        )
        lines.append(f"Travel time stated: {i.travel.minutes} min {how}.")
    for label, place in (("Coming from", i.coming_from), ("Heading to", i.heading_to)):
        if place:
            lines.append(
                f"{label}: {place.name} ({place.lat},{place.lng})"
                if place.found
                else f"{label} « {place.text} »: not found, ask the person to name it otherwise."
            )
    params = i.zone_params.model_dump(exclude_none=True)
    if params:
        lines.append(f"zone_around parameters: {json.dumps(params, ensure_ascii=False)}")
    for n, c in enumerate(out.candidates, 1):
        codes = ", ".join(f"{k.code} ({k.distance_m} m)" for k in c.codes) or "none listed"
        kind = f"{c.class_label}, " if c.class_label else ""
        lines.append(
            f"{n}. {c.name} ({kind}{chain_text(c.admin)}), confidence {c.confidence:.2f}. "
            f"Codes nearby: {codes}. The person picks the building at {c.pick_url}"
        )
    lines.append(out.attribution)
    return "\n".join(lines)


def _clause(data: dict | None) -> ClausePlace | None:
    if not data:
        return None
    return ClausePlace(**{k: data.get(k) for k in ("text", "found", "name", "lat", "lng")})


def _zone_params(data: dict) -> ZoneParams:
    return ZoneParams(
        relation=data.get("relation"),
        distance_m=data.get("distance_m"),
        minutes=data.get("minutes"),
        profile=data.get("profile"),
        coming_from=data.get("from"),
        heading_to=data.get("towards"),
    )


def _candidate(c: dict, settings: Settings) -> Candidate:
    return Candidate(
        name=c["name"],
        ref_id=c.get("ref_id") or None,
        class_label=c.get("class_label"),
        confidence=c["confidence"],
        lat=c["lat"],
        lng=c["lng"],
        matched_alias=c.get("matched_alias"),
        admin=admin(c.get("admin")),
        codes=[code_row(k, settings) for k in c.get("codes", [])],
        pick_url=c.get("pick_url") or f"{settings.site_url}/pick?near={c['lat']},{c['lng']}",
    )


def register(server: MCPServer, settings: Settings, ui: dict | None = None) -> None:
    """`ui` binds the map tools to the widget (`_meta.ui`), when it is built."""

    @server.tool(
        meta=ui,
        title="Find a landmark described in words",
        annotations=READ_ONLY,
        description=(
            "Use this when someone describes where they are or live with a landmark: « près "
            "de l'église FJKM Ambohimanarina », « akaikin'ny tsena », a market, a school, a "
            "pharmacy, a business. Returns the areas the words may name, ranked landmark "
            "candidates with their Region > District > Commune > Fokontany, codes nearby "
            "and a pick link. When `ambiguous`, ask the `question` it gives. Then use "
            "zone_around on the chosen landmark: never pick the person's house from words."
        ),
    )
    async def find_landmark(
        query: Annotated[str, Field(description="The description, 2 to 120 characters.")],
        ctx: Context,
        area: Annotated[
            str | None,
            Field(
                description=(
                    "Only places inside this area: a town (Antananarivo, Toamasina…), a Region, "
                    "District, Commune or Fokontany name, or a pcode (MG…)."
                )
            ),
        ] = None,
        near_lat: Annotated[
            float | None, Field(description="Favour places near this point.")
        ] = None,
        near_lng: Annotated[float | None, Field(description="With near_lat.")] = None,
        max_candidates: Annotated[int | None, Field(description="1 to 10, default 5.")] = None,
    ) -> Annotated[CallToolResult, FindLandmarkResult]:
        try:
            q = validation.query(query)
            area_text = validation.area(area)
            near = validation.optional_point(near_lat, near_lng)
            n = validation.count(
                max_candidates, config.DEFAULT_CANDIDATES, config.MAX_CANDIDATES, "max_candidates"
            )
        except validation.InvalidInput as exc:
            raise ToolError(str(exc)) from None
        within = None
        if area_text:
            within = area_text.upper() if validation.is_pcode(area_text) else area_text
        async with api_for(ctx, settings) as api:
            data = await api.get(
                "/landmarks/resolve/",
                {
                    "q": q,
                    "within": within,
                    "candidates": n,
                    "near": f"{near[0]},{near[1]}" if near else None,
                },
            )
        i = data.get("interpreted") or {}
        area_in = i.get("area")
        q_in = data.get("question")
        out = FindLandmarkResult(
            ambiguous=bool(data.get("ambiguous")),
            interpreted=Interpreted(
                place_text=i.get("place_text") or "",
                relation=i.get("relation"),
                stated_distance_m=i.get("stated_distance_m"),
                relation_distance_m=i.get("relation_distance_m"),
                area=Area(**{k: area_in.get(k) for k in ("level", "name", "pcode")})
                if area_in
                else None,
                area_candidates=[
                    AreaCandidate(
                        level=a["level"],
                        name=a["name"],
                        pcodes=a["pcodes"],
                        commune=Unit(**a["commune"]) if a.get("commune") else None,
                    )
                    for a in i.get("area_candidates", [])
                ],
                found_in_area=i.get("found_in_area", True),
                travel=Travel(**i["travel"]) if i.get("travel") else None,
                coming_from=_clause(i.get("coming_from")),
                heading_to=_clause(i.get("heading_to")),
                zone_params=_zone_params(i.get("zone_params") or {}),
            ),
            candidates=[_candidate(c, settings) for c in data.get("candidates", [])],
            question=Question(
                text_fr=q_in["text_fr"],
                text_mg=q_in["text_mg"],
                options=[
                    QuestionOption(candidate=o["candidate"], name=o["name"], hint_fr=o["hint_fr"])
                    for o in q_in.get("options", [])
                ],
            )
            if q_in
            else None,
            hint=data.get("hint"),
            attribution=data.get("attribution") or "",
        )
        return result(out, _find_text(out))

    @server.tool(
        meta=ui,
        title="The zone around a landmark",
        annotations=READ_ONLY,
        description=(
            "Use this once a landmark is chosen (from find_landmark): give its lat and lng "
            "and find_landmark's `zone_params` (relation, distance, travel time, where the "
            "person comes from or heads to). « Après X en venant de Y » gives the stretch of "
            "road past X; « à 5 minutes à pied de X » the places that far. Returns the zone, "
            "its Fokontany, how many buildings it holds, up to 20 codes and `pick_url`. Words "
            "stop at the zone: send the person the pick link (or ask them to share their "
            "location) so they choose their own building."
        ),
    )
    async def zone_around(
        lat: float,
        lng: float,
        ctx: Context,
        relation: Annotated[
            str | None, Field(description="From find_landmark's interpreted.relation.")
        ] = None,
        distance_m: Annotated[
            int | None, Field(description="A distance the person stated.")
        ] = None,
        radius_m: Annotated[int | None, Field(description="Override the radius, max 500.")] = None,
        minutes: Annotated[
            int | None, Field(description="A travel time the person stated, 1 to 30.")
        ] = None,
        profile: Annotated[
            Literal["foot", "car"] | None, Field(description="How that time is travelled.")
        ] = None,
        coming_from: Annotated[
            str | None,
            Field(description="Where the person comes from: lat,lng, a code or a ref_id."),
        ] = None,
        heading_to: Annotated[
            str | None, Field(description="Where they head after the landmark, same forms.")
        ] = None,
    ) -> Annotated[CallToolResult, ZoneResult]:
        try:
            point = validation.point(lat, lng)
            rel = validation.choice(relation, RELATIONS, "relation")
            dist = validation.optional_int(distance_m, 1, config.DISTANCE_MAX_M, "distance_m")
            radius = validation.optional_int(radius_m, 1, config.RADIUS_MAX_M, "radius_m")
            mins = validation.optional_int(minutes, 1, config.MINUTES_MAX, "minutes")
            origin = validation.place(coming_from, "coming_from", required=False)
            target = validation.place(heading_to, "heading_to", required=False)
        except validation.InvalidInput as exc:
            raise ToolError(str(exc)) from None
        async with api_for(ctx, settings) as api:
            data = await api.get(
                "/landmarks/zone/",
                {
                    "lat": point[0],
                    "lng": point[1],
                    "relation": rel,
                    "distance_m": dist,
                    "radius_m": radius,
                    "minutes": mins,
                    "profile": profile,
                    "from": origin,
                    "towards": target,
                },
            )
        out = ZoneResult(
            kind=data.get("kind") or "circle",
            lat=point[0],
            lng=point[1],
            radius_m=data["radius_m"],
            relation=data.get("relation"),
            minutes=data.get("minutes"),
            profile=data.get("profile"),
            length_m=data.get("length_m"),
            shape=data.get("shape"),
            hint=data.get("hint"),
            admin=admin(data.get("admin")),
            buildings_in_zone=data["buildings_in_zone"],
            codes=[code_row(c, settings) for c in data.get("codes", [])],
            verified_codes=data.get("verified_codes", []),
            truncated=bool(data.get("truncated")),
            pick_url=data["pick_url"],
            attribution=attribution(data.get("attribution")),
        )
        if out.kind == "stretch":
            where = f"along {out.length_m} m of road"
        elif out.kind == "ring":
            how = "on foot" if out.profile == "foot" else "by car"
            where = f"about {out.minutes} min {how} away"
        else:
            where = f"within {out.radius_m} m"
        text = (
            f"{out.buildings_in_zone} buildings {where} ({chain_text(out.admin)}). "
            f"Ask the person to pick theirs: {out.pick_url}"
        )
        if out.hint == "add_origin":
            text += "\n« Après » or « avant » needs a direction: ask where the person comes from."
        elif out.hint == "routing_unavailable":
            text += "\nRouting is unavailable: this is a plain circle around the landmark."
        elif out.hint == "no_place_at_that_time":
            text += "\nNo place found at that travel time: check the time with the person."
        if out.verified_codes:
            text += f"\nVerified codes in the zone: {', '.join(out.verified_codes)}."
        return result(out, text)

    @server.tool(
        title="Send feedback to Adiresy",
        annotations=WRITES,
        description=(
            "Use this when the person confirms something the map does not know: a local "
            "name for a place (kind=alias, with text and target), a missing landmark "
            "(kind=missing_landmark, with name, class_key, lat, lng) or a place on the wrong "
            "spot (kind=wrong_place, with target and note). Ask the person before sending. "
            "The Adiresy team reviews each one; nothing changes on the map right away."
        ),
    )
    async def send_feedback(
        kind: Literal["alias", "missing_landmark", "wrong_place"],
        ctx: Context,
        text: Annotated[str | None, Field(description="alias: the name people use.")] = None,
        language: Annotated[Literal["fr", "mg", "en"], Field(description="Of the name.")] = "fr",
        landmark_id: Annotated[
            str | None, Field(description="Target: a community landmark id.")
        ] = None,
        listing_id: Annotated[
            str | None, Field(description="Target: a business listing id.")
        ] = None,
        osm_type: Annotated[
            Literal["node", "way", "relation"] | None, Field(description="Target: an OSM place.")
        ] = None,
        osm_id: Annotated[int | None, Field(description="With osm_type.")] = None,
        name: Annotated[str | None, Field(description="missing_landmark: its name.")] = None,
        class_key: Annotated[
            str | None,
            Field(description="missing_landmark: a key from adiresy://landmark-classes."),
        ] = None,
        lat: Annotated[float | None, Field(description="missing_landmark: where it is.")] = None,
        lng: Annotated[float | None, Field(description="With lat.")] = None,
        note: Annotated[str | None, Field(description="wrong_place: what is wrong.")] = None,
    ) -> Annotated[CallToolResult, FeedbackResult]:
        payload: dict[str, Any] = {"kind": kind, "language": language}
        try:
            target = {
                k: v
                for k, v in (
                    ("landmark_id", landmark_id),
                    ("listing_id", listing_id),
                    ("osm_type", osm_type),
                    ("osm_id", osm_id),
                )
                if v
            }
            if kind in ("alias", "wrong_place") and not target:
                raise validation.InvalidInput(
                    "target is required: landmark_id, listing_id, or osm_type with osm_id."
                )
            if kind == "alias":
                payload["text"] = validation.text(
                    text, config.FEEDBACK_TEXT_MAX, "text", required=True
                )
            elif kind == "missing_landmark":
                payload["name"] = validation.text(
                    name, config.FEEDBACK_TEXT_MAX, "name", required=True
                )
                payload["class_key"] = validation.text(class_key, 60, "class_key", required=True)
                payload["lat"], payload["lng"] = validation.point(lat, lng)
            else:
                payload["note"] = validation.text(
                    note, config.FEEDBACK_NOTE_MAX, "note", required=True
                )
        except validation.InvalidInput as exc:
            raise ToolError(str(exc)) from None
        if target:
            payload["target"] = target
        async with api_for(ctx, settings) as api:
            data = await api.post("/landmarks/feedback/", payload)
        out = FeedbackResult(**{k: data[k] for k in ("kind", "id", "status", "message_fr")})
        return result(out, "Sent. The Adiresy team reviews it before it shows on the map.")
