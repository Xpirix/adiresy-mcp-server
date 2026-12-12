"""Routes on Adiresy's own OSRM (spec F): directions in local wording, the
order of a delivery round, travel times and a meeting point."""

from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult
from pydantic import BaseModel, Field

from .. import config, validation
from ..common import READ_ONLY, Code, Unit, api_for, code_row, result
from ..config import Settings

Profile = Literal["car", "foot"]
PLACE_HELP = "An address code (or its adiresy.mg link), a ref_id from find_landmark or lat,lng."


class Place(BaseModel):
    kind: str = Field(description="code, landmark or point.")
    label: str
    lat: float
    lng: float
    code: str | None = None
    url: str | None = None
    ref_id: str | None = None


class StepLandmark(BaseModel):
    name: str
    class_label: str | None = None
    distance_m: int | None = None


class Step(BaseModel):
    instruction_fr: str
    instruction_mg: str = Field(description="Malagasy draft, still being checked.")
    distance_m: int
    duration_s: int
    lat: float
    lng: float
    road: str | None = Field(None, description="Kind of road: Grand axe … Petite rue.")
    landmark: StepLandmark | None = None


class Notes(BaseModel):
    fr: list[str]
    mg: list[str] = Field(description="Malagasy drafts.")


class RouteResult(BaseModel):
    origin: Place
    destination: Place
    profile: str
    distance_m: int
    duration_s: int
    summary_fr: str
    line: dict[str, Any] = Field(description="GeoJSON LineString, simplified.")
    steps: list[Step]
    notes: Notes = Field(description="Say these: car times stand in for motorbikes; estimates.")
    attribution: str


class TripStop(BaseModel):
    stop: int | None = Field(description="Index in the stops you gave; null for the return.")
    place: Place
    leg_duration_s: int | None = None
    leg_distance_m: int | None = None
    arrive_after_s: int
    commune: Unit | None = None


class TripResult(BaseModel):
    start: Place
    order: list[int] = Field(description="The stops' indices in visiting order.")
    stops: list[TripStop]
    return_to_start: bool
    duration_s: int
    distance_m: int
    summary_fr: str
    line: dict[str, Any] | None = None
    unreachable_stops: list[int] = Field(description="Stops off the road network.")
    notes: Notes
    attribution: str


class TableResult(BaseModel):
    sources: list[Place]
    destinations: list[Place]
    durations_s: list[list[int | None]] = Field(description="One row per source.")
    distances_m: list[list[int | None]]
    profile: str
    notes: Notes


class MeetingCandidate(BaseModel):
    name: str
    class_label: str | None = None
    lat: float
    lng: float
    minutes_from_a: int
    minutes_from_b: int
    fokontany: Unit | None = None
    code: Code | None = Field(None, description="The nearest building's code, to share.")


class MeetingResult(BaseModel):
    a: Place
    b: Place
    profile_a: str
    profile_b: str
    distance_apart_m: int
    candidates: list[MeetingCandidate]
    hint: str | None = Field(None, description="no_public_landmark: none found between them.")
    notes: Notes
    attribution: str


def _place(data: dict) -> Place:
    return Place(**{k: data.get(k) for k in Place.model_fields})


def _notes(data: dict) -> Notes:
    notes = data.get("notes") or {}
    return Notes(fr=notes.get("fr", []), mg=notes.get("mg", []))


def _minutes(seconds: int | None) -> str:
    if seconds is None:
        return "?"
    minutes = max(1, -(-seconds // 60))
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d}"


def _route_text(out: RouteResult) -> str:
    lines = [f"{out.summary_fr} from {out.origin.label} to {out.destination.label}."]
    lines += [f"{n}. {s.instruction_fr}" for n, s in enumerate(out.steps, 1)]
    lines += out.notes.fr
    lines.append(out.attribution)
    return "\n".join(lines)


def _trip_text(out: TripResult) -> str:
    lines = [out.summary_fr + "."]
    for n, s in enumerate(out.stops, 1):
        where = s.place.code or s.place.label
        commune = f", {s.commune.name}" if s.commune else ""
        label = "Back to start" if s.stop is None else f"Stop {s.stop}"
        lines.append(f"{n}. {label}: {where}{commune}, after {_minutes(s.arrive_after_s)}")
    if out.unreachable_stops:
        lines.append(f"Off the road network: stops {out.unreachable_stops}.")
    lines += out.notes.fr
    return "\n".join(lines)


def register(server: MCPServer, settings: Settings, ui: dict | None = None) -> None:
    @server.tool(
        meta=ui,
        title="Directions in local wording",
        annotations=READ_ONLY,
        description=(
            "Use this for directions between two places: codes, landmarks (their ref_id "
            "from find_landmark) or lat,lng. Steps name the kind of road and the landmark "
            "at each turn (« Près de la pharmacie X, tournez à droite sur la petite rue »), "
            "never street names nobody uses. Times are estimates: say the notes it returns."
        ),
    )
    async def route(
        origin: Annotated[str, Field(description="Start. " + PLACE_HELP)],
        destination: Annotated[str, Field(description="End. " + PLACE_HELP)],
        ctx: Context,
        profile: Annotated[
            Profile, Field(description="car (also for motorbikes) or foot.")
        ] = "car",
    ) -> Annotated[CallToolResult, RouteResult]:
        try:
            a = validation.place(origin, "origin")
            b = validation.place(destination, "destination")
        except validation.InvalidInput as exc:
            raise ToolError(str(exc)) from None
        async with api_for(ctx, settings) as api:
            data = await api.get("/routes/route/", {"from": a, "to": b, "profile": profile})
        out = RouteResult(
            origin=_place(data["from"]),
            destination=_place(data["to"]),
            profile=data["profile"],
            distance_m=data["distance_m"],
            duration_s=data["duration_s"],
            summary_fr=data["summary_fr"],
            line=data["line"],
            steps=[
                Step(
                    instruction_fr=s["instruction_fr"],
                    instruction_mg=s["instruction_mg"],
                    distance_m=s["distance_m"],
                    duration_s=s["duration_s"],
                    lat=s["location"]["lat"],
                    lng=s["location"]["lng"],
                    road=(s.get("road") or {}).get("label"),
                    landmark=StepLandmark(
                        **{k: s["landmark"].get(k) for k in StepLandmark.model_fields}
                    )
                    if s.get("landmark")
                    else None,
                )
                for s in data.get("steps", [])
            ],
            notes=_notes(data),
            attribution=data.get("attribution") or "",
        )
        return result(out, _route_text(out))

    @server.tool(
        meta=ui,
        title="Plan a delivery round",
        annotations=READ_ONLY,
        description=(
            "Use this to order up to 25 stops from a start (codes, ref_ids or lat,lng): "
            "the visiting order, each leg's time and when each stop is reached. "
            "group_by_commune keeps each Commune's stops together; return_to_start closes "
            "the loop. Car times stand in for motorbikes."
        ),
    )
    async def plan_trip(
        start: Annotated[str, Field(description="Where the round starts. " + PLACE_HELP)],
        stops: Annotated[list[str], Field(description="The stops, 1 to 25. " + PLACE_HELP)],
        ctx: Context,
        profile: Annotated[
            Profile, Field(description="car (also for motorbikes) or foot.")
        ] = "car",
        return_to_start: bool = False,
        group_by_commune: bool = False,
    ) -> Annotated[CallToolResult, TripResult]:
        try:
            first = validation.place(start, "start")
            rest = validation.places(stops, "stops", config.TRIP_MAX_STOPS)
        except validation.InvalidInput as exc:
            raise ToolError(str(exc)) from None
        async with api_for(ctx, settings) as api:
            data = await api.post(
                "/routes/trip/",
                {
                    "start": first,
                    "stops": rest,
                    "profile": profile,
                    "return_to_start": return_to_start,
                    "group_by_commune": group_by_commune,
                },
            )
        out = TripResult(
            start=_place(data["start"]),
            order=data["order"],
            stops=[
                TripStop(
                    stop=s["stop"],
                    place=_place(s["point"]),
                    leg_duration_s=s.get("leg_duration_s"),
                    leg_distance_m=s.get("leg_distance_m"),
                    arrive_after_s=s["arrive_after_s"],
                    commune=Unit(**s["commune"]) if s.get("commune") else None,
                )
                for s in data["stops"]
            ],
            return_to_start=data["return_to_start"],
            duration_s=data["duration_s"],
            distance_m=data["distance_m"],
            summary_fr=data["summary_fr"],
            line=data.get("line"),
            unreachable_stops=data.get("unreachable_stops", []),
            notes=_notes(data),
            attribution=data.get("attribution") or "",
        )
        return result(out, _trip_text(out))

    @server.tool(
        title="Travel times between places",
        annotations=READ_ONLY,
        description=(
            "Use this to compare travel times: from each source to each destination (codes, "
            "ref_ids or lat,lng), at most 100 pairs. For checks such as « which courier is "
            "closest ». Times are estimates; null means off the road network."
        ),
    )
    async def travel_times(
        sources: Annotated[list[str], Field(description="Starting places. " + PLACE_HELP)],
        destinations: Annotated[list[str], Field(description="Arrivals. " + PLACE_HELP)],
        ctx: Context,
        profile: Annotated[
            Profile, Field(description="car (also for motorbikes) or foot.")
        ] = "car",
    ) -> Annotated[CallToolResult, TableResult]:
        try:
            src = validation.places(sources, "sources", config.TABLE_MAX_CELLS)
            dst = validation.places(destinations, "destinations", config.TABLE_MAX_CELLS)
            if len(src) * len(dst) > config.TABLE_MAX_CELLS:
                raise validation.InvalidInput(
                    f"{config.TABLE_MAX_CELLS} pairs at most (sources × destinations)."
                )
        except validation.InvalidInput as exc:
            raise ToolError(str(exc)) from None
        async with api_for(ctx, settings) as api:
            data = await api.post(
                "/routes/table/", {"sources": src, "destinations": dst, "profile": profile}
            )
        out = TableResult(
            sources=[_place(p) for p in data["sources"]],
            destinations=[_place(p) for p in data["destinations"]],
            durations_s=data["durations_s"],
            distances_m=data["distances_m"],
            profile=data["profile"],
            notes=_notes(data),
        )
        lines = [
            f"{s.code or s.label} → {d.code or d.label}: {_minutes(out.durations_s[i][j])}"
            for i, s in enumerate(out.sources)
            for j, d in enumerate(out.destinations)
        ]
        return result(out, "\n".join(lines + out.notes.fr))

    @server.tool(
        meta=ui,
        title="Suggest where two people can meet",
        annotations=READ_ONLY,
        description=(
            "Use this when two people (a courier and a customer) need a place to meet: "
            "known public landmarks between them (markets, churches, stations, schools), "
            "ranked by the longer of the two trips, with minutes from each side and the "
            "nearest code to share. a and b are codes, ref_ids or lat,lng."
        ),
    )
    async def suggest_meeting_point(
        a: Annotated[str, Field(description="First person. " + PLACE_HELP)],
        b: Annotated[str, Field(description="Second person. " + PLACE_HELP)],
        ctx: Context,
        profile_a: Annotated[Profile, Field(description="How a travels.")] = "car",
        profile_b: Annotated[
            Profile | None, Field(description="How b travels; default as a.")
        ] = None,
    ) -> Annotated[CallToolResult, MeetingResult]:
        try:
            first = validation.place(a, "a")
            second = validation.place(b, "b")
        except validation.InvalidInput as exc:
            raise ToolError(str(exc)) from None
        async with api_for(ctx, settings) as api:
            data = await api.get(
                "/routes/meeting-point/",
                {
                    "a": first,
                    "b": second,
                    "profile": profile_a,
                    "profile_b": profile_b,
                },
            )
        out = MeetingResult(
            a=_place(data["a"]),
            b=_place(data["b"]),
            profile_a=data["profile_a"],
            profile_b=data["profile_b"],
            distance_apart_m=data["distance_apart_m"],
            candidates=[
                MeetingCandidate(
                    name=c["name"],
                    class_label=c.get("class_label"),
                    lat=c["lat"],
                    lng=c["lng"],
                    minutes_from_a=c["minutes_from_a"],
                    minutes_from_b=c["minutes_from_b"],
                    fokontany=Unit(**c["fokontany"]) if c.get("fokontany") else None,
                    code=code_row(c["code"], settings) if c.get("code") else None,
                )
                for c in data.get("candidates", [])
            ],
            hint=data.get("hint"),
            notes=_notes(data),
            attribution=data.get("attribution") or "",
        )
        if not out.candidates:
            text = "No known public place between them. Suggest one of their own landmarks instead."
        else:
            text = "\n".join(
                f"{n}. {c.name} ({c.class_label or 'lieu public'}"
                + (f", Fokontany {c.fokontany.name}" if c.fokontany else "")
                + f"): {c.minutes_from_a} min for a, {c.minutes_from_b} min for b"
                + (f". Code {c.code.code} {c.code.url}" if c.code else "")
                for n, c in enumerate(out.candidates, 1)
            )
        return result(out, "\n".join([text, *out.notes.fr, out.attribution]))
