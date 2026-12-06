"""Contract tests per tool against a mocked API (spec E, Tests): input
validation, output schema, error mapping. Calls go through the real
Streamable HTTP app, so header handling is tested as clients use it."""

import json

import httpx
import pytest
from starlette.testclient import TestClient

from adiresy_mcp import server as srv
from adiresy_mcp.config import Settings

SETTINGS = Settings(
    api_url="http://api.test", site_url="https://adiresy.mg", allowed_hosts=["testserver"],
)
KEY = {"X-Adiresy-Key": "k-123"}

CANDIDATE = {
    "name": "Lycée Andohalo", "kind": "poi", "source": "osm",
    "ref": {"osm_type": "node", "osm_id": 1}, "class_label": "Lycée",
    "lat": -18.92, "lng": 47.53, "confidence": 0.86, "matched_alias": None,
    "areas": [
        {"level": "fokontany", "name": "Andohalo", "pcode": "MG11101006001"},
        {"level": "commune", "name": "6e Arrondissement", "pcode": "MG11101006"},
    ],
    "codes": [
        {"code": "101-ARR6-50418", "distance_m": 14,
         "url": "https://adiresy.mg/101-ARR6-50418", "is_verified": False},
    ],
}
RESOLVE = {
    "interpreted": {"place_text": "lycee andohalo", "relation": "near", "area": None},
    "ambiguous": False, "candidates": [CANDIDATE],
    "attribution": "Données © contributeurs OpenStreetMap",
}
ADDRESS = {
    "canonical_code": "101-ARR6-50418", "fokontany_name": "Andohalo",
    "commune_name": "6e Arrondissement", "district_name": "Antananarivo-Renivohitra",
    "region_name": "Analamanga", "latitude": -18.92, "longitude": 47.53, "is_verified": True,
}
LANDMARKS = {
    "summary_fr": "Près du Lycée Andohalo (47 m au sud), Fokontany Andohalo",
    "items": [{"name": "Lycée Andohalo", "class_label": "Lycée", "distance_m": 47,
               "bearing": "sud", "relation": "near", "lat": 0, "lng": 0}],
    "areas": [{"level": "fokontany", "name": "Andohalo", "pcode": "MG11101006001"}],
    "attribution": "Données © contributeurs OpenStreetMap",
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
    monkeypatch.setattr(srv, "api_transport", httpx.MockTransport(fake.handler))
    return fake


@pytest.fixture
def client():
    app = srv.build_server(SETTINGS).streamable_http_app()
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


def test_tools_are_read_only_with_output_schemas(client):
    tools = rpc(client, "tools/list", {})["tools"]
    assert {t["name"] for t in tools} == {
        "find_place", "addresses_near", "get_address", "describe_location",
    }
    for tool in tools:
        hints = {k: tool["annotations"].get(k)
                 for k in ("readOnlyHint", "idempotentHint", "openWorldHint")}
        assert hints == {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False}
        assert tool["outputSchema"]["type"] == "object"


def test_initialize_sends_the_instructions(client):
    res = rpc(client, "initialize", {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    })
    assert "Never invent a code" in res["instructions"]
    assert "Fokontany" in res["instructions"]


# ── Keys ─────────────────────────────────────────────────────────────────────


def test_no_key_is_an_error_with_the_key_page(client, api):
    text = error_text(call(client, "get_address", {"code": "101-ARR6-50418"}, headers={}))
    assert "https://adiresy.mg/dashboard/keys/new" in text
    assert api.requests == []


@pytest.mark.parametrize("headers", [
    {"X-Adiresy-Key": "k-123"},
    {"Authorization": "Bearer k-123"},
])
def test_key_is_forwarded_with_the_client_header(client, api, headers):
    api.on("/addresses/101-ARR6-50418/", {**ADDRESS, "landmarks": LANDMARKS})
    res = call(client, "get_address", {"code": "101-ARR6-50418"}, headers=headers)
    assert not res.get("isError")
    sent = api.requests[0].headers
    assert sent["X-Adiresy-Key"] == "k-123"
    assert sent["X-Adiresy-Client"] == "mcp"


# ── Input validation: no API call, no quota spent ────────────────────────────


@pytest.mark.parametrize(("tool", "args", "says"), [
    ("find_place", {"query": "a"}, "at least 2"),
    ("find_place", {"query": "x" * 121}, "120"),
    ("find_place", {"query": "lycée", "max_candidates": 11}, "max_candidates"),
    ("find_place", {"query": "lycée", "max_candidates": 0}, "max_candidates"),
    ("find_place", {"query": "lycée", "near_lat": -18.9}, "lat and lng"),
    ("addresses_near", {"lat": -18.9, "lng": 47.5, "radius_m": 501}, "radius_m"),
    ("addresses_near", {"lat": -18.9, "lng": 47.5, "limit": 21}, "limit"),
    ("addresses_near", {"lat": 100, "lng": 47.5}, "-90..90"),
    ("describe_location", {"lat": -18.9, "lng": 200}, "-180..180"),
    ("get_address", {"code": "Analakely"}, "101-ARR6-50418"),
    ("get_address", {"code": "101-ARR6-504"}, "101-ARR6-50418"),
])
def test_bad_input_never_reaches_the_api(client, api, tool, args, says):
    assert says in error_text(call(client, tool, args))
    assert api.requests == []


# ── find_place ───────────────────────────────────────────────────────────────


def test_find_place_returns_candidates_with_links(client, api):
    api.on("/landmarks/resolve/", RESOLVE)
    res = call(client, "find_place", {
        "query": "akaikin'ny lycée Andohalo", "max_candidates": 3,
        "near_lat": -18.9, "near_lng": 47.5,
    })
    assert api.params() == {
        "q": "akaikin'ny lycée Andohalo", "candidates": "3", "near": "-18.9,47.5",
    }
    out = res["structuredContent"]
    cand = out["candidates"][0]
    assert cand["codes"][0]["url"] == "https://adiresy.mg/101-ARR6-50418"
    assert cand["map_url"].startswith("https://adiresy.mg/map?near=-18.92,47.53&name=")
    assert out["interpreted"]["relation"] == "near"
    text = res["content"][0]["text"]
    assert "101-ARR6-50418" in text and "Ambiguous" not in text


@pytest.mark.parametrize(("data", "says"), [
    ({**RESOLVE, "ambiguous": True}, "ask the person which"),
    ({**RESOLVE, "candidates": [], "hint": "add_area"}, "Fokontany, Commune or town"),
    ({**RESOLVE, "candidates": [], "hint": "rephrase"}, "another landmark"),
])
def test_find_place_text_guides_the_model(client, api, data, says):
    api.on("/landmarks/resolve/", data)
    assert says in call(client, "find_place", {"query": "lycée"})["content"][0]["text"]


def _geo(results_by_level: dict[str, list[dict]]):
    return {level: {"count": len(r), "results": r} for level, r in results_by_level.items()}


@pytest.mark.parametrize(("area", "geo", "within", "q"), [
    ("MG11101006", {}, "MG11101006", "lycée"),
    ("Andohalo", {"fokontany": [{"name": "Andohalo", "pcode": "MG11101006001"},
                                {"name": "Andohalobe", "pcode": "MG23207151006"}]},
     "MG11101006001", "lycée"),
    # No unit has that exact name: the API reads it (towns) as a strict filter.
    ("Tana", {}, "Tana", "lycée"),
])
def test_area_becomes_a_strict_within(client, api, area, geo, within, q):
    for level, path in (("commune", "communes"), ("fokontany", "fokontany"),
                        ("district", "districts")):
        api.on(f"/geo/{path}/", _geo(geo).get(level, {"count": 0, "results": []}))
    api.on("/landmarks/resolve/", RESOLVE)
    call(client, "find_place", {"query": "lycée", "area": area})
    params = api.params()
    assert params.get("within") == within and params["q"] == q


def test_area_naming_several_places_is_listed(client, api):
    api.on("/geo/communes/", {"count": 1, "results": [
        {"name": "Alarobia", "pcode": "MG11102010", "district_name": "Antananarivo-Avaradrano"},
    ]})
    api.on("/geo/fokontany/", {"count": 1, "results": [
        {"name": "Alarobia", "pcode": "MG31301001002", "commune_name": "Toamasina I"},
    ]})
    api.on("/geo/districts/", {"count": 0, "results": []})
    text = error_text(call(client, "find_place", {"query": "CENI", "area": "Alarobia"}))
    assert "Commune Alarobia (Antananarivo-Avaradrano, pcode MG11102010)" in text
    assert "Fokontany Alarobia (Toamasina I" in text
    assert not any(r.url.path.endswith("/landmarks/resolve/") for r in api.requests)


def test_area_the_api_does_not_know_is_a_tool_error(client, api):
    for path in ("communes", "fokontany", "districts"):
        api.on(f"/geo/{path}/", {"count": 0, "results": []})
    api.on("/landmarks/resolve/", status=400, body={
        "status": "error", "code": "INVALID_PARAMS", "field": "within",
        "message": "Aucune zone ne s'appelle « Xyz ».",
    })
    text = error_text(call(client, "find_place", {"query": "CENI", "area": "Xyz"}))
    assert "Aucune zone" in text and "pass its pcode as area" in text


# ── Error mapping ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("status", "body", "says"), [
    (401, {"status": "error"}, "refused this key"),
    (403, {"status": "error"}, "/dashboard/keys/new"),
    (429, {"status": "error", "code": "RATE_LIMITED", "reason": "area_limit"},
     "too many different areas"),
    (429, {"status": "error"}, "hourly quota"),
    (400, {"status": "error", "message": "q est trop long."}, "q est trop long."),
    (500, {"status": "error"}, "unavailable"),
])
def test_api_errors_become_tool_errors(client, api, status, body, says):
    api.on("/landmarks/resolve/", status=status, body=body)
    assert says in error_text(call(client, "find_place", {"query": "lycée"}))


def test_unknown_code_is_an_error(client, api):
    assert "Not found" in error_text(call(client, "get_address", {"code": "101-ARR6-99999"}))


# ── addresses_near, get_address, describe_location ───────────────────────────


def test_addresses_near_lists_codes(client, api):
    row = {**ADDRESS, "distance_m": 0}
    second = {**row, "canonical_code": "101-ARR6-50422", "distance_m": 30.6}
    api.on("/addresses/reverse/", {**row, "candidates": [row, second]})
    res = call(client, "addresses_near", {"lat": -18.92, "lng": 47.53, "limit": 2})
    assert api.params() == {"lat": "-18.92", "lng": "47.53", "radius": "150", "limit": "2"}
    codes = res["structuredContent"]["codes"]
    assert [c["code"] for c in codes] == ["101-ARR6-50418", "101-ARR6-50422"]
    assert codes[1]["url"] == "https://adiresy.mg/101-ARR6-50422"
    assert codes[1]["distance_m"] == 31  # whole metres, the API measures to the edge


def test_addresses_near_without_buildings_is_empty(client, api):
    api.on("/addresses/reverse/", status=404, body={"status": "error", "message": "Aucune"})
    res = call(client, "addresses_near", {"lat": -18.92, "lng": 47.53, "radius_m": 50})
    assert res["structuredContent"] == {"codes": []}
    assert "No building within 50 m" in res["content"][0]["text"]


def test_get_address_reads_a_link(client, api):
    api.on("/addresses/101-ARR6-50418/", {**ADDRESS, "landmarks": LANDMARKS})
    res = call(client, "get_address", {"code": "https://adiresy.mg/101-arr6-50418"})
    assert api.params() == {"include": "landmarks"}
    out = res["structuredContent"]
    assert out["landmark_sentence"].startswith("Près du Lycée Andohalo")
    assert out["url"] == "https://adiresy.mg/101-ARR6-50418"
    text = res["content"][0]["text"]
    assert "Fokontany Andohalo, Commune 6e Arrondissement" in text and "Verified" in text


def test_describe_location(client, api):
    api.on("/landmarks/describe/", LANDMARKS)
    res = call(client, "describe_location", {"lat": -18.92, "lng": 47.53})
    out = res["structuredContent"]
    assert out["landmarks"][0] == {
        "name": "Lycée Andohalo", "class_label": "Lycée", "distance_m": 47,
        "bearing": "sud", "relation": "near",
    }
    assert res["content"][0]["text"] == LANDMARKS["summary_fr"]
    json.dumps(out)  # serialisable as sent
