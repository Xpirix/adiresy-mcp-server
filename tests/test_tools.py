"""Contract tests per tool against a mocked API (spec E, Tests): input
validation, output schema, error mapping. Calls go through the real
Streamable HTTP app, so header handling is tested as clients use it."""

import json

import httpx
import pytest
from starlette.testclient import TestClient

from adiresy_mcp import common, resources, widget
from adiresy_mcp import server as srv
from adiresy_mcp.config import Settings

SETTINGS = Settings(
    api_url="http://api.test",
    site_url="https://adiresy.mg",
    allowed_hosts=["testserver"],
    widget_path=None,  # the map has its own tests below
)
KEY = {"X-Adiresy-Key": "k-123"}

ADMIN = {
    "region": {"name": "Analamanga", "pcode": "MG11"},
    "district": {"name": "Antananarivo-Renivohitra", "pcode": "MG11101"},
    "commune": {"name": "6e Arrondissement", "pcode": "MG11101006"},
    "fokontany": {"name": "Andohalo", "pcode": "MG11101006001"},
    "boundary_version": "cod-ab-mdg, adapté · 2026-06-10",
}
OSM = "Données © contributeurs OpenStreetMap"
CANDIDATE = {
    "name": "Lycée Andohalo",
    "kind": "poi",
    "source": "osm",
    "ref": {"osm_type": "node", "osm_id": 1},
    "class_label": "Lycée",
    "lat": -18.92,
    "lng": 47.53,
    "confidence": 0.86,
    "matched_alias": None,
    "areas": [{"level": "fokontany", "name": "Andohalo", "pcode": "MG11101006001"}],
    "admin": ADMIN,
    "codes": [
        {
            "code": "101-ARR6-50418",
            "distance_m": 14,
            "url": "https://adiresy.mg/101-ARR6-50418",
            "is_verified": False,
        },
    ],
    "pick_url": "https://adiresy.mg/pick?near=-18.920000,47.530000&r=150",
}
RESOLVE = {
    "interpreted": {
        "place_text": "lycee andohalo",
        "relation": "near",
        "stated_distance_m": None,
        "relation_distance_m": 150,
        "area": None,
        "area_candidates": [],
        "found_in_area": True,
    },
    "ambiguous": False,
    "candidates": [CANDIDATE],
    "attribution": OSM,
}
QUESTION = {
    "text_fr": "Lequel est-ce : 1) Eglise FJKM (Fokontany Isotry) ; 2) Eglise FJKM "
    "(Fokontany Andohalo) ?",
    "text_mg": "Iza amin'ireto…",
    "mg_is_draft": True,
    "options": [
        {
            "candidate": 0,
            "name": "Eglise FJKM",
            "hint_fr": "Fokontany Isotry",
            "hint_mg": "Fokontany Isotry",
        }
    ],
}
ADDRESS = {
    "canonical_code": "101-ARR6-50418",
    "fokontany_name": "Andohalo",
    "commune_name": "6e Arrondissement",
    "district_name": "Antananarivo-Renivohitra",
    "region_name": "Analamanga",
    "latitude": -18.92,
    "longitude": 47.53,
    "is_verified": True,
}
LANDMARKS = {
    "summary_fr": "Près du Lycée Andohalo (47 m au sud), Fokontany Andohalo",
    "items": [
        {
            "name": "Lycée Andohalo",
            "class_label": "Lycée",
            "distance_m": 47,
            "bearing": "sud",
            "relation": "near",
            "lat": 0,
            "lng": 0,
            "named": True,
        }
    ],
    "areas": [{"level": "fokontany", "name": "Andohalo", "pcode": "MG11101006001"}],
    "road": None,
    "attribution": OSM,
}
ROAD = {"class": "local", "label": "Petite rue", "name": None, "distance_m": 9.6}
HAZARDS = {
    "flood": {"level": 2, "label_fr": "moyen", "label_mg": "antonony"},
    "landslide": {"level": 0, "label_fr": "nul", "label_mg": "tsy misy"},
    "scale": "0 (nul) à 4 (très élevé)",
    "level_of": "fokontany",
    "note_fr": "Niveau du Fokontany entier (BNGRC), pas du bâtiment.",
    "source": "BNGRC",
}
CONTEXT = {
    "admin": ADMIN,
    "road": ROAD,
    "hazards": HAZARDS,
    "attribution": [OSM],
    "sentence_fr": "Fokontany Andohalo, 47 m au sud du Lycée Andohalo, sur une petite rue",
}


class FakeAPI:
    """Routes by path; records every request."""

    def __init__(self):
        self.routes: dict[str, tuple[int, dict]] = {}
        self.requests: list[httpx.Request] = []

    def on(self, path: str, data=None, status: int = 200, body: dict | None = None):
        self.routes[path] = (status, body if body is not None else {"status": "ok", "data": data})

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix("/api/v1")
        status, body = self.routes.get(path, (404, {"status": "error", "message": "Not found"}))
        return httpx.Response(status, json=body)

    def params(self, n: int = -1) -> dict:
        return dict(self.requests[n].url.params)


@pytest.fixture
def api(monkeypatch):
    fake = FakeAPI()
    monkeypatch.setattr(common, "api_transport", httpx.MockTransport(fake.handler))
    resources._cache.clear()
    return fake


@pytest.fixture
def client():
    app = srv.build_app(SETTINGS)
    with TestClient(app) as c:
        yield c


def rpc(client, method: str, params: dict, headers: dict | None = None) -> dict:
    response = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers={"Accept": "application/json, text/event-stream", **(headers or {})},
    )
    assert response.status_code == 200, response.text
    return response.json()["result"]


def call(client, tool: str, args: dict, headers: dict | None = KEY) -> dict:
    return rpc(client, "tools/call", {"name": tool, "arguments": args}, headers)


def error_text(res: dict) -> str:
    assert res["isError"] is True
    return res["content"][0]["text"]


# ── Discovery ────────────────────────────────────────────────────────────────

READ_TOOLS = {
    "resolve_code",
    "describe_address",
    "locate_point",
    "find_landmark",
    "zone_around",
    "search",
    "describe_area",
    "read_resource",
    "route",
    "plan_trip",
    "travel_times",
    "suggest_meeting_point",
}


def test_tools_and_their_hints(client):
    tools = {t["name"]: t for t in rpc(client, "tools/list", {})["tools"]}
    assert set(tools) == READ_TOOLS | {"send_feedback"}
    for name in READ_TOOLS:
        hints = tools[name]["annotations"]
        assert (hints["readOnlyHint"], hints["idempotentHint"], hints["openWorldHint"]) == (
            True,
            True,
            False,
        )
    feedback = tools["send_feedback"]["annotations"]
    assert feedback["readOnlyHint"] is False and feedback["destructiveHint"] is False
    for name in READ_TOOLS - {"read_resource"}:
        assert tools[name]["outputSchema"]["type"] == "object"


def test_initialize_sends_the_flow_and_the_rules(client):
    res = rpc(
        client,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"},
        },
    )
    text = res["instructions"]
    assert "Never pick a house from words" in text
    assert "never make one up" in text and "Fokontany" in text
    assert "—" not in text


def test_resources_are_listed(client):
    uris = {r["uri"] for r in rpc(client, "resources/list", {})["resources"]}
    assert uris == {
        "adiresy://code-format",
        "adiresy://admin-hierarchy",
        "adiresy://landmark-classes",
    }
    templates = rpc(client, "resources/templates/list", {})["resourceTemplates"]
    assert [t["uriTemplate"] for t in templates] == ["adiresy://code-format/{district}"]


# ── Keys ─────────────────────────────────────────────────────────────────────


def test_no_key_is_an_error_with_the_key_page(client, api):
    text = error_text(call(client, "resolve_code", {"code": "101-ARR6-50418"}, headers={}))
    assert "https://adiresy.mg/dashboard/keys/new" in text
    assert api.requests == []


@pytest.mark.parametrize(
    "headers",
    [
        {"X-Adiresy-Key": "k-123"},
        {"Authorization": "Bearer k-123"},
    ],
)
def test_key_is_forwarded_with_the_client_header(client, api, headers):
    api.on("/addresses/101-ARR6-50418/", {**ADDRESS, "landmarks": LANDMARKS, "context": CONTEXT})
    res = call(client, "resolve_code", {"code": "101-ARR6-50418"}, headers=headers)
    assert not res.get("isError")
    sent = api.requests[0].headers
    assert sent["X-Adiresy-Key"] == "k-123"
    assert sent["X-Adiresy-Client"] == "mcp"


class _NoHeaders:
    headers = None


@pytest.mark.parametrize(("service_key", "expected"), [("k-local", "k-local"), (None, None)])
def test_stdio_uses_the_environment_key(service_key, expected):
    settings = Settings(api_url="http://api.test", service_key=service_key, widget_path=None)
    if expected:
        assert srv._key(_NoHeaders(), settings) == expected
    else:
        with pytest.raises(Exception, match="ADIRESY_API_KEY"):
            srv._key(_NoHeaders(), settings)


# ── Input validation: no API call, no quota spent ────────────────────────────


@pytest.mark.parametrize(
    ("tool", "args", "says"),
    [
        ("find_landmark", {"query": "a"}, "at least 2"),
        ("find_landmark", {"query": "x" * 121}, "120"),
        ("find_landmark", {"query": "lycée", "max_candidates": 11}, "max_candidates"),
        ("find_landmark", {"query": "lycée", "near_lat": -18.9}, "lat and lng"),
        ("zone_around", {"lat": -18.9, "lng": 47.5, "radius_m": 501}, "radius_m"),
        ("zone_around", {"lat": -18.9, "lng": 47.5, "relation": "inside"}, "relation"),
        ("zone_around", {"lat": -18.9, "lng": 47.5, "distance_m": 5000}, "distance_m"),
        ("locate_point", {"lat": 100, "lng": 47.5}, "-90..90"),
        ("resolve_code", {"code": "Analakely"}, "never complete it"),
        ("describe_address", {"code": "101-ARR6-504"}, "never complete it"),
        ("describe_area", {"area": "Analakely"}, "pcode"),
        ("search", {"query": "x", "limit": 3}, "at least 2"),
        ("search", {"query": "pharmacie", "limit": 21}, "limit"),
        ("send_feedback", {"kind": "alias", "text": "Tsena Be"}, "target is required"),
        ("send_feedback", {"kind": "alias", "landmark_id": "x"}, "text is required"),
        (
            "send_feedback",
            {"kind": "missing_landmark", "name": "Arrêt", "class_key": "amenity/taxi"},
            "lat and lng",
        ),
        (
            "send_feedback",
            {"kind": "wrong_place", "osm_type": "node", "osm_id": 1},
            "note is required",
        ),
    ],
)
def test_bad_input_never_reaches_the_api(client, api, tool, args, says):
    assert says in error_text(call(client, tool, args))
    assert api.requests == []


# ── Error mapping ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("status", "body", "says"),
    [
        (401, {"status": "error"}, "refused this key"),
        (403, {"status": "error"}, "/dashboard/keys/new"),
        (
            429,
            {"status": "error", "code": "RATE_LIMITED", "reason": "area_limit"},
            "too many different areas",
        ),
        (429, {"status": "error"}, "hourly quota"),
        (400, {"status": "error", "message": "q est trop long."}, "q est trop long."),
        (500, {"status": "error"}, "unavailable"),
    ],
)
def test_api_errors_become_tool_errors(client, api, status, body, says):
    api.on("/landmarks/resolve/", status=status, body=body)
    assert says in error_text(call(client, "find_landmark", {"query": "lycée"}))


def test_unknown_code_is_an_error(client, api):
    assert "Not found" in error_text(call(client, "resolve_code", {"code": "101-ARR6-99999"}))


# ── find_landmark ────────────────────────────────────────────────────────────


def test_find_landmark_returns_chains_codes_and_pick_links(client, api):
    api.on("/landmarks/resolve/", RESOLVE)
    res = call(
        client,
        "find_landmark",
        {
            "query": "akaikin'ny lycée Andohalo",
            "max_candidates": 3,
            "near_lat": -18.9,
            "near_lng": 47.5,
        },
    )
    assert api.params() == {
        "q": "akaikin'ny lycée Andohalo",
        "candidates": "3",
        "near": "-18.9,47.5",
    }
    out = res["structuredContent"]
    cand = out["candidates"][0]
    assert cand["admin"]["fokontany"] == {"name": "Andohalo", "pcode": "MG11101006001"}
    assert cand["admin"]["boundary_version"].startswith("cod-ab-mdg")
    assert cand["pick_url"].startswith("https://adiresy.mg/pick?near=")
    assert out["interpreted"]["relation_distance_m"] == 150
    text = res["content"][0]["text"]
    assert "Fokontany Andohalo, Commune 6e Arrondissement" in text and "Ambiguous" not in text


def test_find_landmark_relays_the_question(client, api):
    two = [{**CANDIDATE, "name": "Eglise FJKM"}, {**CANDIDATE, "name": "Eglise FJKM", "lat": -18.0}]
    api.on(
        "/landmarks/resolve/",
        {**RESOLVE, "ambiguous": True, "candidates": two, "question": QUESTION},
    )
    res = call(client, "find_landmark", {"query": "église FJKM"})
    assert res["structuredContent"]["question"]["text_fr"] == QUESTION["text_fr"]
    assert f"Ask the person: {QUESTION['text_fr']}" in res["content"][0]["text"]


def test_find_landmark_lists_namesake_areas(client, api):
    areas = [
        {
            "level": "fokontany",
            "name": "Ambohimanarina",
            "pcodes": ["MG72711430007"],
            "commune": {"name": "Maroambihy", "pcode": "MG72711430"},
        },
        {
            "level": "fokontany",
            "name": "Ambohimanarina",
            "pcodes": ["MG11106371018"],
            "commune": {"name": "Ambohitrolomahitsy", "pcode": "MG11106371"},
        },
    ]
    interpreted = {
        **RESOLVE["interpreted"],
        "area_candidates": areas,
        "found_in_area": False,
        "area": {"level": "fokontany", "name": "Ambohimanarina", "pcode": "MG72711430007"},
    }
    api.on("/landmarks/resolve/", {**RESOLVE, "interpreted": interpreted, "hint": "not_in_area"})
    text = call(client, "find_landmark", {"query": "Ambohimanarina, église FJKM"})["content"][0][
        "text"
    ]
    assert "Fokontany Ambohimanarina (Commune Maroambihy)" in text
    assert "Ask the person for another landmark" in text
    assert "Lycée Andohalo" not in text  # candidates from elsewhere are not offered


@pytest.mark.parametrize(
    ("area", "within"),
    [
        ("mg11101006", "MG11101006"),
        ("Antsirabe", "Antsirabe"),
        ("Tana", "Tana"),
    ],
)
def test_area_becomes_a_strict_within(client, api, area, within):
    api.on("/landmarks/resolve/", RESOLVE)
    call(client, "find_landmark", {"query": "lycée", "area": area})
    assert api.params().get("within") == within
    assert [r.url.path for r in api.requests] == ["/api/v1/landmarks/resolve/"]


def test_area_naming_several_places_is_relayed(client, api):
    api.on(
        "/landmarks/resolve/",
        status=400,
        body={
            "status": "error",
            "code": "INVALID_PARAMS",
            "field": "within",
            "message": "Plusieurs zones s'appellent « Alarobia » : Commune Alarobia "
            "(Antananarivo-Avaradrano, MG11102010). Précisez le pcode.",
        },
    )
    text = error_text(call(client, "find_landmark", {"query": "CENI", "area": "Alarobia"}))
    assert "Commune Alarobia (Antananarivo-Avaradrano, MG11102010)" in text
    assert "pass its pcode as area" in text


# ── zone_around, locate_point, resolve_code, describe_address ────────────────


def test_zone_around_gives_the_pick_link(client, api):
    api.on(
        "/landmarks/zone/",
        {
            "center": {"lat": -18.92, "lng": 47.53},
            "radius_m": 70,
            "relation": "behind",
            "admin": ADMIN,
            "buildings_in_zone": 34,
            "truncated": True,
            "codes": CANDIDATE["codes"],
            "verified_codes": [],
            "pick_url": "https://adiresy.mg/pick?near=-18.920000,47.530000&r=70",
            "note_fr": "…",
            "attribution": [OSM],
        },
    )
    res = call(client, "zone_around", {"lat": -18.92, "lng": 47.53, "relation": "behind"})
    assert api.params() == {"lat": "-18.92", "lng": "47.53", "relation": "behind"}
    out = res["structuredContent"]
    assert out["radius_m"] == 70 and out["truncated"] is True
    assert "34 buildings within 70 m" in res["content"][0]["text"]
    assert "pick theirs: https://adiresy.mg/pick?near=" in res["content"][0]["text"]


def test_zone_around_follows_a_direction(client, api):
    api.on(
        "/landmarks/zone/",
        {
            "kind": "stretch",
            "center": {"lat": -18.91, "lng": 47.52},
            "radius_m": 240,
            "relation": "after",
            "profile": "car",
            "minutes": None,
            "length_m": 400,
            "shape": {"type": "LineString", "coordinates": [[47.52, -18.91], [47.52, -18.90]]},
            "admin": ADMIN,
            "buildings_in_zone": 35,
            "truncated": True,
            "codes": CANDIDATE["codes"],
            "verified_codes": [],
            "pick_url": "https://adiresy.mg/pick?near=-18.910000,47.520000&r=240",
            "attribution": [OSM],
        },
    )
    res = call(
        client,
        "zone_around",
        {
            "lat": -18.91,
            "lng": 47.52,
            "relation": "after",
            "profile": "car",
            "coming_from": "-18.913,47.521",
        },
    )
    assert api.params() == {
        "lat": "-18.91",
        "lng": "47.52",
        "relation": "after",
        "profile": "car",
        "from": "-18.913,47.521",
    }
    out = res["structuredContent"]
    assert out["kind"] == "stretch" and out["length_m"] == 400
    assert "35 buildings along 400 m of road" in res["content"][0]["text"]
    assert "minutes" in error_text(
        call(client, "zone_around", {"lat": -18.9, "lng": 47.5, "minutes": 90})
    )


def test_find_landmark_hands_over_zone_params(client, api):
    interpreted = {
        **RESOLVE["interpreted"],
        "relation": "after",
        "travel": {"minutes": 10, "profile": "foot", "profile_assumed": True},
        "coming_from": {
            "text": "analakely",
            "found": True,
            "name": "Analakely",
            "lat": -18.908,
            "lng": 47.526,
            "ref_id": "osm:N5",
        },
        "heading_to": None,
        "zone_params": {
            "relation": "after",
            "minutes": 10,
            "profile": "foot",
            "from": "-18.908,47.526",
        },
    }
    api.on(
        "/landmarks/resolve/",
        {**RESOLVE, "interpreted": interpreted, "candidates": [{**CANDIDATE, "ref_id": "osm:N1"}]},
    )
    res = call(client, "find_landmark", {"query": "à 10 min après le lycée en venant d'Analakely"})
    out = res["structuredContent"]
    assert out["interpreted"]["zone_params"] == {
        "relation": "after",
        "distance_m": None,
        "minutes": 10,
        "profile": "foot",
        "coming_from": "-18.908,47.526",
        "heading_to": None,
    }
    assert out["candidates"][0]["ref_id"] == "osm:N1"
    text = res["content"][0]["text"]
    assert "Travel time stated: 10 min on foot (assumed)." in text
    assert "Coming from: Analakely" in text and '"coming_from": "-18.908,47.526"' in text


NOTES = {"fr": ["Pas de profil moto : …", "Estimations."], "mg": ["…"]}
POINT_A = {"kind": "point", "label": "-18.91000,47.52000", "lat": -18.91, "lng": 47.52}
CODE_B = {
    "kind": "code",
    "label": "101-ARR6-50418",
    "lat": -18.92,
    "lng": 47.53,
    "code": "101-ARR6-50418",
    "url": "https://adiresy.mg/101-ARR6-50418",
}


def test_route_in_local_wording(client, api):
    api.on(
        "/routes/route/",
        {
            "from": POINT_A,
            "to": CODE_B,
            "profile": "car",
            "distance_m": 2300,
            "duration_s": 282,
            "summary_fr": "5 min en voiture, 2,3 km",
            "line": {"type": "LineString", "coordinates": [[47.52, -18.91], [47.53, -18.92]]},
            "steps": [
                {
                    "instruction_fr": "Près de la Poste, tournez à droite (200 m)",
                    "instruction_mg": "…",
                    "maneuver": "turn",
                    "modifier": "right",
                    "distance_m": 200,
                    "duration_s": 30,
                    "location": {"lat": -18.91, "lng": 47.52},
                    "road": {"class": "local", "label": "Petite rue"},
                    "landmark": {
                        "name": "Poste",
                        "class_label": "Bureau de poste",
                        "distance_m": 20,
                        "ref_id": "osm:N9",
                    },
                }
            ],
            "notes": NOTES,
            "attribution": OSM,
        },
    )
    res = call(
        client,
        "route",
        {"origin": "-18.91,47.52", "destination": "https://adiresy.mg/101-arr6-50418"},
    )
    assert api.params() == {"from": "-18.91,47.52", "to": "101-ARR6-50418", "profile": "car"}
    out = res["structuredContent"]
    assert (
        out["steps"][0]["road"] == "Petite rue" and out["steps"][0]["landmark"]["name"] == "Poste"
    )
    text = res["content"][0]["text"]
    assert text.startswith("5 min en voiture, 2,3 km from -18.91000,47.52000 to 101-ARR6-50418.")
    assert "1. Près de la Poste" in text and "Pas de profil moto" in text


def test_routing_down_is_said(client, api):
    api.on(
        "/routes/route/",
        status=503,
        body={
            "status": "error",
            "code": "ROUTING_UNAVAILABLE",
            "message": "Le calcul d'itinéraire est indisponible pour le moment.",
        },
    )
    res = call(client, "route", {"origin": "-18.91,47.52", "destination": "-18.92,47.53"})
    assert "itinéraire est indisponible" in error_text(res)


def test_plan_trip_posts_the_stops(client, api):
    api.on(
        "/routes/trip/",
        {
            "start": POINT_A,
            "order": [1, 0],
            "stops": [
                {
                    "stop": 1,
                    "point": CODE_B,
                    "leg_duration_s": 120,
                    "leg_distance_m": 900,
                    "arrive_after_s": 120,
                    "commune": ADMIN["commune"],
                },
                {
                    "stop": 0,
                    "point": POINT_A,
                    "leg_duration_s": 60,
                    "leg_distance_m": 400,
                    "arrive_after_s": 180,
                    "commune": ADMIN["commune"],
                },
            ],
            "return_to_start": False,
            "duration_s": 180,
            "distance_m": 1300,
            "summary_fr": "2 arrêts, 3 min en voiture",
            "line": None,
            "unreachable_stops": [],
            "notes": NOTES,
            "attribution": OSM,
        },
    )
    res = call(
        client,
        "plan_trip",
        {
            "start": "-18.91,47.52",
            "stops": ["-18.90,47.52", "101-ARR6-50418"],
            "group_by_commune": True,
        },
    )
    sent = json.loads(api.requests[-1].content)
    assert sent == {
        "start": "-18.91,47.52",
        "stops": ["-18.90,47.52", "101-ARR6-50418"],
        "profile": "car",
        "return_to_start": False,
        "group_by_commune": True,
    }
    assert res["structuredContent"]["order"] == [1, 0]
    assert "1. Stop 1: 101-ARR6-50418, 6e Arrondissement, after 2 min" in res["content"][0]["text"]
    too_many = call(client, "plan_trip", {"start": "-18.91,47.52", "stops": ["-18.9,47.5"] * 26})
    assert "25 places at most" in error_text(too_many)


def test_travel_times_caps_pairs(client, api):
    api.on(
        "/routes/table/",
        {
            "sources": [POINT_A],
            "destinations": [CODE_B],
            "durations_s": [[282]],
            "distances_m": [[2300]],
            "profile": "car",
            "notes": NOTES,
        },
    )
    res = call(
        client, "travel_times", {"sources": ["-18.91,47.52"], "destinations": ["101-ARR6-50418"]}
    )
    assert "-18.91000,47.52000 → 101-ARR6-50418: 5 min" in res["content"][0]["text"]
    over = call(
        client,
        "travel_times",
        {"sources": ["-18.9,47.5"] * 11, "destinations": ["-18.9,47.5"] * 10},
    )
    assert "100 pairs at most" in error_text(over)


def test_suggest_meeting_point(client, api):
    api.on(
        "/routes/meeting-point/",
        {
            "a": POINT_A,
            "b": CODE_B,
            "profile_a": "car",
            "profile_b": "foot",
            "distance_apart_m": 3400,
            "candidates": [
                {
                    "name": "Tsena Analakely",
                    "class_label": "Marché",
                    "lat": -18.905,
                    "lng": 47.525,
                    "ref_id": "osm:N3",
                    "minutes_from_a": 6,
                    "minutes_from_b": 18,
                    "fokontany": ADMIN["fokontany"],
                    "code": CANDIDATE["codes"][0],
                }
            ],
            "notes": NOTES,
            "attribution": OSM,
        },
    )
    res = call(
        client,
        "suggest_meeting_point",
        {"a": "-18.91,47.52", "b": "101-ARR6-50418", "profile_b": "foot"},
    )
    assert api.params() == {
        "a": "-18.91,47.52",
        "b": "101-ARR6-50418",
        "profile": "car",
        "profile_b": "foot",
    }
    text = res["content"][0]["text"]
    assert text.startswith(
        "1. Tsena Analakely (Marché, Fokontany Andohalo): 6 min for a, 18 min for b"
    )
    assert "Code 101-ARR6-50418 https://adiresy.mg/101-ARR6-50418" in text


def test_locate_point(client, api):
    api.on(
        "/locate/",
        {
            "point": {"lat": -18.92, "lng": 47.53},
            "admin": ADMIN,
            "in_madagascar": True,
            "codes": [
                {
                    "code": "101-ARR6-50418",
                    "url": "https://adiresy.mg/101-ARR6-50418",
                    "distance_m": 0.4,
                    "is_verified": False,
                    "inside": True,
                }
            ],
            "landmarks": LANDMARKS,
            "road": ROAD,
            "hazards": HAZARDS,
            "attribution": [OSM],
        },
    )
    res = call(client, "locate_point", {"lat": -18.92, "lng": 47.53})
    out = res["structuredContent"]
    assert out["codes"][0]["distance_m"] == 0
    assert out["road"] == {"tier": "local", "label": "Petite rue", "name": None, "distance_m": 10}
    assert "hazards" not in out
    assert common.attribution([OSM, "Flood and landslide risk indices: BNGRC."]) == [OSM]
    text = res["content"][0]["text"]
    assert "Road: Petite rue." in text and "flood" not in text.lower()


def test_locate_point_outside_madagascar(client, api):
    api.on(
        "/locate/",
        {
            "admin": {"boundary_version": "v"},
            "in_madagascar": False,
            "codes": [],
            "landmarks": {},
            "road": None,
            "hazards": None,
            "attribution": [],
        },
    )
    res = call(client, "locate_point", {"lat": 0, "lng": 0})
    assert "outside Madagascar" in res["content"][0]["text"]


def test_resolve_code_reads_a_link_and_the_context(client, api):
    api.on("/addresses/101-ARR6-50418/", {**ADDRESS, "landmarks": LANDMARKS, "context": CONTEXT})
    res = call(client, "resolve_code", {"code": "https://adiresy.mg/101-arr6-50418"})
    assert api.params() == {"include": "landmarks,context"}
    out = res["structuredContent"]
    assert out["admin"]["commune"]["pcode"] == "MG11101006"
    assert out["sentence_fr"].endswith("sur une petite rue")
    assert out["url"] == "https://adiresy.mg/101-ARR6-50418"
    text = res["content"][0]["text"]
    assert text.startswith("101-ARR6-50418: Fokontany Andohalo, Commune 6e Arrondissement")
    # The API sends the Fokontany hazards; the MCP leaves them out for now.
    assert "Verified" in text and "BNGRC" not in text and "hazards" not in out


def test_describe_address_marks_malagasy_as_draft(client, api):
    api.on(
        "/addresses/101-ARR6-50418/describe/",
        {
            "code": "101-ARR6-50418",
            "url": "https://adiresy.mg/101-ARR6-50418",
            "sentence": "Fokontany Andohalo, 47 metatra atsimo amin'ny Lycée Andohalo",
            "lang": "mg",
            "draft": True,
            "relation": "distance",
            "admin": ADMIN,
            "attribution": [OSM],
        },
    )
    res = call(client, "describe_address", {"code": "101-ARR6-50418", "lang": "mg"})
    assert api.params() == {"lang": "mg"}
    assert res["structuredContent"]["draft"] is True
    assert "draft" in res["content"][0]["text"]


# ── search, describe_area ────────────────────────────────────────────────────


PLACES = {
    "intent": {
        "activity_keys": ["amenity/pharmacy"],
        "group": None,
        "label": "Pharmacies près de l'église",
        "place": None,
        "near_me": False,
    },
    "results": [
        {
            "kind": "poi",
            "name": "Pharmacie Iarivo",
            "activity_label": "Pharmacie",
            "lat": -18.9,
            "lng": 47.52,
            "distance_m": 120.2,
            "fokontany": "Analakely",
            "commune": "1er Arrondissement",
            "address_code": "101-1ERA-25150",
        }
    ],
    "total": 1,
    "page": 1,
    "page_size": 8,
    "scope": "near",
    "anchor": {
        "text": "eglise fjkm",
        "relation": "near",
        "radius_m": 500,
        "found_in_area": True,
        "ambiguous": True,
        "landmark": {"name": "Eglise FJKM Isotry"},
        "alternatives": [],
        "question": QUESTION,
        "area_pcode": None,
    },
}


def test_search_by_activity_near_a_landmark(client, api):
    api.on("/search/places/", PLACES)
    res = call(client, "search", {"query": "pharmacie près de l'église FJKM"})
    assert [r.url.path for r in api.requests] == ["/api/v1/search/places/"]
    out = res["structuredContent"]
    assert out["anchor"]["landmark"] == "Eglise FJKM Isotry"
    assert out["hits"][0] == {
        "kind": "place",
        "name": "Pharmacie Iarivo",
        "detail": "Pharmacie · Analakely, 1er Arrondissement",
        "lat": -18.9,
        "lng": 47.52,
        "distance_m": 120,
        "code": "101-1ERA-25150",
        "url": "https://adiresy.mg/101-1ERA-25150",
        "level": None,
        "pcode": None,
    }
    text = res["content"][0]["text"]
    assert "Around Eglise FJKM Isotry." in text and "check with the person" in text


def test_search_by_name_falls_back_to_autocomplete(client, api):
    api.on("/search/places/", {"intent": None, "results": [], "total": 0, "scope": "all"})
    api.on(
        "/search/autocomplete/",
        {
            "regions": [],
            "districts": [],
            "communes": [],
            "listings": [],
            "others": [],
            "fokontany": [
                {
                    "type": "fokontany",
                    "name": "Andohalo",
                    "pcode": "MG11101006001",
                    "commune": "6e Arrondissement",
                    "district": "Antananarivo-Renivohitra",
                    "centroid": [47.53, -18.92],
                }
            ],
            "addresses": [
                {
                    "type": "address",
                    "code": "101-ARR6-50418",
                    "fokontany": "Andohalo",
                    "commune": "6e Arrondissement",
                    "lat": -18.92,
                    "lng": 47.53,
                }
            ],
        },
    )
    res = call(client, "search", {"query": "andohalo"})
    hits = res["structuredContent"]["hits"]
    assert [h["kind"] for h in hits] == ["code", "area"]
    assert hits[1]["lat"] == -18.92 and hits[1]["pcode"] == "MG11101006001"
    assert "Fokontany Andohalo (MG11101006001)" in res["content"][0]["text"]


def test_search_anchor_not_found(client, api):
    api.on(
        "/search/places/",
        {
            **PLACES,
            "results": [],
            "total": 0,
            "anchor": {
                **PLACES["anchor"],
                "landmark": None,
                "found_in_area": False,
                "question": None,
            },
        },
    )
    text = call(client, "search", {"query": "pharmacie près du temple"})["content"][0]["text"]
    assert "No landmark « eglise fjkm » found" in text


def test_describe_area(client, api):
    api.on(
        "/geo/areas/MG11101006/describe/",
        {
            "level": "commune",
            "name": "6e Arrondissement",
            "pcode": "MG11101006",
            "admin": {**ADMIN, "fokontany": None},
            "counts": {"fokontany": 22},
            "buildings": 40000,
            "population": {"year": 2022, "value": 150000},
            "hazards": {"fokontany_flood_high": 3},
            "roads": [{"class": "local", "label": "Petite rue"}],
            "landmarks": [{"name": "Lycée Andohalo"}],
            "attribution": [OSM],
        },
    )
    res = call(client, "describe_area", {"area": "mg11101006"})
    out = res["structuredContent"]
    assert out["roads"] == ["Petite rue"] and out["counts"] == {"fokontany": 22}
    assert "hazards" not in out
    text = res["content"][0]["text"]
    assert text.startswith("Commune 6e Arrondissement (MG11101006).")
    assert "40000 buildings, 150000 people (2022), 22 fokontany." in text


# ── send_feedback ────────────────────────────────────────────────────────────


def test_send_feedback_posts_one_record(client, api):
    api.on(
        "/landmarks/feedback/",
        {"kind": "alias", "id": "a1", "status": "pending", "message_fr": "Merci"},
    )
    res = call(
        client,
        "send_feedback",
        {"kind": "alias", "text": "Tsena Be", "language": "mg", "osm_type": "node", "osm_id": 42},
    )
    request = api.requests[0]
    assert request.method == "POST"
    assert json.loads(request.content) == {
        "kind": "alias",
        "language": "mg",
        "text": "Tsena Be",
        "target": {"osm_type": "node", "osm_id": 42},
    }
    assert res["structuredContent"]["status"] == "pending"
    assert "reviews it" in res["content"][0]["text"]


def test_feedback_daily_limit_is_relayed(client, api):
    api.on(
        "/landmarks/feedback/",
        status=429,
        body={
            "status": "error",
            "code": "daily_limit",
            "message": "Cette clé a envoyé assez de retours pour aujourd'hui.",
        },
    )
    text = error_text(
        call(client, "send_feedback", {"kind": "wrong_place", "landmark_id": "x", "note": "Fermé"})
    )
    assert "assez de retours" in text


# ── Resources ────────────────────────────────────────────────────────────────


REGIONS = {"count": 1, "next": None, "results": [{"name": "Analamanga", "pcode": "MG11"}]}
DISTRICTS = {
    "count": 1,
    "next": None,
    "results": [
        {
            "name": "Antananarivo-Renivohitra",
            "pcode": "MG11101",
            "short_code": "101",
            "region_pcode": "MG11",
        }
    ],
}
COMMUNES = {
    "count": 1,
    "next": None,
    "results": [{"name": "6e Arrondissement", "pcode": "MG11101006", "short_code": "ARR6"}],
}


def test_read_resource_tool_uses_the_callers_key(client, api):
    api.on("/geo/regions/", REGIONS)
    api.on("/geo/districts/", DISTRICTS)
    res = call(client, "read_resource", {"uri": "adiresy://admin-hierarchy"})
    body = json.loads(res["content"][0]["text"])
    assert body["regions"][0]["districts"][0] == {
        "name": "Antananarivo-Renivohitra",
        "pcode": "MG11101",
        "code": "101",
    }
    assert api.requests[0].headers["X-Adiresy-Key"] == "k-123"


def test_district_abbreviations_by_code_or_pcode(client, api):
    api.on("/geo/districts/", DISTRICTS)
    api.on("/geo/communes/", COMMUNES)
    res = call(client, "read_resource", {"uri": "adiresy://code-format/101"})
    body = json.loads(res["content"][0]["text"])
    assert body == {
        "district": "MG11101",
        "communes": [{"abbreviation": "ARR6", "name": "6e Arrondissement", "pcode": "MG11101006"}],
    }
    assert api.params()["district"] == "MG11101"


def test_code_format_needs_no_api(client, api):
    text = call(client, "read_resource", {"uri": "adiresy://code-format"})["content"][0]["text"]
    assert "never changes" in text and api.requests == []
    assert "Unknown resource" in error_text(call(client, "read_resource", {"uri": "adiresy://x"}))


def test_resource_reads_with_the_servers_own_key(api):
    api.on("/landmarks/classes/", [{"key": "amenity/marketplace", "label": "Marché"}])
    settings = Settings(
        api_url="http://api.test", allowed_hosts=["testserver"], service_key="own", widget_path=None
    )
    with TestClient(srv.build_app(settings)) as c:
        res = rpc(c, "resources/read", {"uri": "adiresy://landmark-classes"})
    assert "Marché" in res["contents"][0]["text"]
    assert api.requests[0].headers["X-Adiresy-Key"] == "own"


def test_resource_without_a_server_key_points_to_the_tool(client, api):
    response = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "resources/read",
            "params": {"uri": "adiresy://admin-hierarchy"},
        },
        headers={"Accept": "application/json, text/event-stream"},
    )
    assert "read_resource" in response.text


# ── The map widget (MCP Apps) ────────────────────────────────────────────────

MAP_TOOLS = {
    "resolve_code",
    "locate_point",
    "find_landmark",
    "zone_around",
    "route",
    "plan_trip",
    "suggest_meeting_point",
}


@pytest.fixture
def map_client(tmp_path):
    page = tmp_path / "map.html"
    page.write_text("<html><script>const SITE='__ADIRESY_SITE__'</script></html>")
    settings = Settings(
        api_url="http://api.test",
        site_url="https://adiresy.mg",
        allowed_hosts=["testserver"],
        widget_path=page,
    )
    with TestClient(srv.build_app(settings)) as c:
        yield c


def test_map_tools_point_at_the_widget(map_client):
    tools = {t["name"]: t for t in rpc(map_client, "tools/list", {})["tools"]}
    for name in MAP_TOOLS:
        assert tools[name]["_meta"]["ui"] == {"resourceUri": widget.MAP_URI}
    for name in ("pick_building", "map_shapes", "map_tile"):
        assert tools[name]["_meta"]["ui"]["visibility"] == ["app"]
    assert "_meta" not in tools["search"] or not tools["search"]["_meta"]


def test_widget_resource_has_the_site_and_csp(map_client):
    res = rpc(map_client, "resources/read", {"uri": widget.MAP_URI})["contents"][0]
    assert res["mimeType"] == "text/html;profile=mcp-app"
    assert "const SITE='https://adiresy.mg'" in res["text"]
    ui = res["_meta"]["ui"]
    assert ui["csp"] == {"resourceDomains": ["https://adiresy.mg"]}
    assert "geolocation" in ui["permissions"]


def test_without_a_built_widget_tools_carry_no_map(client):
    tools = {t["name"]: t for t in rpc(client, "tools/list", {})["tools"]}
    assert "pick_building" not in tools
    assert not (tools["resolve_code"].get("_meta") or {}).get("ui")


def test_pick_building_reads_the_footprint(map_client, api):
    footprint = {"type": "Polygon", "coordinates": [[[47.5, -18.9], [47.5001, -18.9]]]}
    api.on(
        "/addresses/reverse/",
        {
            "canonical_code": "101-ARR6-50418",
            "latitude": -18.92,
            "longitude": 47.53,
            "match": "inside",
            "is_verified": False,
            "fokontany_name": "Andohalo",
            "footprint": footprint,
        },
    )
    out = call(map_client, "pick_building", {"lat": -18.92, "lng": 47.53})["structuredContent"]
    assert api.params() == {"lat": "-18.92", "lng": "47.53", "radius": "30", "include": "footprint"}
    assert out["code"] == "101-ARR6-50418" and out["inside"] is True
    assert out["footprint"] == footprint and out["url"] == "https://adiresy.mg/101-ARR6-50418"


def test_pick_building_misses_without_error(map_client, api):
    out = call(map_client, "pick_building", {"lat": -18.92, "lng": 47.53})
    assert not out.get("isError") and out["structuredContent"]["code"] is None


def test_map_tile_comes_through_the_site_and_is_kept(map_client, monkeypatch):
    seen = []

    def site(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, content=b"\x89PNG", headers={"Content-Type": "image/png"})

    monkeypatch.setattr(common, "api_transport", httpx.MockTransport(site))
    widget._tiles.clear()
    args = {"theme": "dark", "z": 15, "x": 20709, "y": 18137}
    for _ in range(2):
        out = call(map_client, "map_tile", args)
        assert out["content"] == [{"type": "image", "data": "iVBORw==", "mimeType": "image/png"}]
    assert seen == ["https://adiresy.mg/api/basemap/dark/15/20709/18137"]


@pytest.mark.parametrize(
    "args",
    [
        {"theme": "sepia", "z": 3, "x": 1, "y": 1},
        {"theme": "light", "z": 20, "x": 1, "y": 1},
        {"theme": "light", "z": 3, "x": 8, "y": 1},
    ],
)
def test_map_tile_refuses_what_is_not_a_tile(map_client, api, args):
    widget._tiles.clear()
    assert call(map_client, "map_tile", args)["isError"] is True
    assert api.requests == []


def test_map_tile_says_when_the_site_fails(map_client, monkeypatch):
    monkeypatch.setattr(
        common, "api_transport", httpx.MockTransport(lambda r: httpx.Response(502, text="no"))
    )
    widget._tiles.clear()
    out = call(map_client, "map_tile", {"theme": "light", "z": 3, "x": 1, "y": 1})
    assert out["isError"] is True and "unavailable" in out["content"][0]["text"]


def test_map_shapes_reads_footprint_and_outline(map_client, api):
    api.on(
        "/addresses/101-ARR6-50418/",
        {
            "canonical_code": "101-ARR6-50418",
            "footprint": {"type": "Polygon", "coordinates": []},
            "context": {"admin": ADMIN},
        },
    )
    api.on("/geo/fokontany/MG11101006001/geometry/", {"type": "MultiPolygon", "coordinates": []})
    out = call(map_client, "map_shapes", {"code": "101-ARR6-50418"})["structuredContent"]
    assert out["outline"]["type"] == "MultiPolygon"
    assert out["footprint"]["type"] == "Polygon"
    assert [r.url.path for r in api.requests] == [
        "/api/v1/addresses/101-ARR6-50418/",
        "/api/v1/geo/fokontany/MG11101006001/geometry/",
    ]
