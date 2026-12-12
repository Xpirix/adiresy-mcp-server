"""The MCP server against a running Adiresy API (opt-in: `make test-e2e`).

Set ADIRESY_E2E_KEY to an API key; API_INTERNAL_URL and PUBLIC_SITE_URL
default to the local stack (http://127.0.0.1:8000, http://localhost:3001).
Reads only: nothing here writes to the API."""

import dataclasses
import os

import pytest
from starlette.testclient import TestClient

from adiresy_mcp import server as srv
from adiresy_mcp.config import Settings

KEY = os.environ.get("ADIRESY_E2E_KEY", "").strip()
pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(not KEY, reason="set ADIRESY_E2E_KEY to run against a live API"),
]
# Analakely, Antananarivo: dense enough to have codes, landmarks and roads.
LAT, LNG = -18.9083, 47.5262
BRIEF_TOOLS = {
    "resolve_code",
    "locate_point",
    "search",
    "find_landmark",
    "zone_around",
    "describe_address",
    "describe_area",
    "send_feedback",
    "read_resource",
    "route",
    "plan_trip",
    "travel_times",
    "suggest_meeting_point",
}


@pytest.fixture(scope="module")
def mcp():
    # The local stack unless told otherwise: never another server by default.
    os.environ.setdefault("API_INTERNAL_URL", "http://127.0.0.1:8000")
    os.environ.setdefault("PUBLIC_SITE_URL", "http://localhost:3001")
    settings = dataclasses.replace(Settings.from_env(), allowed_hosts=["testserver"])
    with TestClient(srv.build_app(settings)) as client:

        def rpc(method: str, params: dict) -> dict:
            response = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                headers={"Accept": "application/json, text/event-stream", "X-Adiresy-Key": KEY},
            )
            assert response.status_code == 200, response.text
            return response.json()["result"]

        yield rpc


def call(mcp, name: str, **args) -> dict:
    result = mcp("tools/call", {"name": name, "arguments": args})
    assert not result.get("isError"), result["content"][0]["text"]
    return result["structuredContent"]


def test_the_brief_tools_and_the_map_are_listed(mcp):
    tools = {t["name"] for t in mcp("tools/list", {})["tools"]}
    assert BRIEF_TOOLS <= tools
    resources = {r["uri"] for r in mcp("resources/list", {})["resources"]}
    assert "ui://adiresy/map" in resources
    page = mcp("resources/read", {"uri": "ui://adiresy/map"})["contents"][0]
    assert page["mimeType"] == "text/html;profile=mcp-app" and "map_tile" in page["text"]


def test_a_point_its_code_and_its_sentence(mcp):
    here = call(mcp, "locate_point", lat=LAT, lng=LNG)
    assert here["admin"]["fokontany"]["pcode"] and here["admin"]["boundary_version"]
    code = here["codes"][0]["code"]
    found = call(mcp, "resolve_code", code=code)
    assert found["code"] == code and found["admin"]["commune"]["pcode"]
    said = call(mcp, "describe_address", code=code)
    assert said["sentence"].startswith("Fokontany ")


def test_landmark_zone_and_route(mcp):
    found = call(mcp, "find_landmark", query="près de la Poste Antaninarenina")
    first = found["candidates"][0]
    zone = call(
        mcp,
        "zone_around",
        lat=first["lat"],
        lng=first["lng"],
        relation=found["interpreted"]["relation"],
    )
    assert zone["pick_url"] and zone["buildings_in_zone"] > 0
    trip = call(mcp, "route", origin=first["ref_id"], destination=f"{LAT},{LNG}", profile="foot")
    assert trip["steps"] and trip["notes"]["fr"]


def test_pick_building_and_a_map_tile(mcp):
    picked = call(mcp, "pick_building", lat=LAT, lng=LNG)
    assert picked["code"] is None or picked["url"]
    tile = mcp(
        "tools/call",
        {"name": "map_tile", "arguments": {"theme": "light", "z": 15, "x": 20709, "y": 18137}},
    )
    assert tile["content"][0]["type"] == "image"
