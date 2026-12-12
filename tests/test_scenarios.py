"""The scenario questions (tests/scenarios/questions.csv) through the MCP
tools, against the API answers recorded for them. Each test makes the calls an
agent would and checks what the person would be told: the admin chain, the
question on ambiguity, a pick_url rather than a guessed house, the notes."""

import csv
import json
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from adiresy_mcp import common
from adiresy_mcp import server as srv
from adiresy_mcp.config import Settings

HERE = Path(__file__).parent / "scenarios"
QUESTIONS = {r["id"]: r for r in csv.DictReader((HERE / "questions.csv").open(encoding="utf-8"))}
SETTINGS = Settings(
    api_url="http://api.test",
    site_url="https://adiresy.mg",
    allowed_hosts=["testserver"],
    widget_path=None,
)
KEY = {"X-Adiresy-Key": "k-123"}
CODE = "101-ARR6-50418"


class Replay:
    """Serves one scenario's recorded answers, in order, and fails on a call
    the agent did not make when the scenario was recorded."""

    def __init__(self, scenario: str):
        self.calls = json.loads((HERE / f"{scenario}.json").read_text(encoding="utf-8"))["calls"]
        self.next = 0
        self.params: list[dict] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v1")
        assert self.next < len(self.calls), f"unexpected {request.method} {path}"
        call = self.calls[self.next]
        assert (request.method, path) == (call["method"], call["path"])
        self.next += 1
        sent = json.loads(request.content) if request.content else dict(request.url.params)
        self.params.append(sent)
        return httpx.Response(call["status"], json=call["body"])

    def skip(self, n: int = 1):
        """Recorded calls the MCP never makes: it refuses the input first."""
        self.next += n

    def done(self):
        assert self.next == len(self.calls), "the agent skipped recorded calls"


@pytest.fixture
def agent(request, monkeypatch):
    scenario = request.node.get_closest_marker("scenario").args[0]
    replay = Replay(scenario)
    monkeypatch.setattr(common, "api_transport", httpx.MockTransport(replay.handler))
    with TestClient(srv.build_app(SETTINGS)) as client:

        def tool(name: str, **args) -> dict:
            response = client.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": args},
                },
                headers={"Accept": "application/json, text/event-stream", **KEY},
            )
            assert response.status_code == 200, response.text
            return response.json()["result"]

        tool.replay = replay
        yield tool
    replay.done()


def text(result: dict) -> str:
    return result["content"][0]["text"]


def chain_ok(admin: dict, commune: str, fokontany: str):
    assert admin["commune"]["pcode"] == commune
    assert admin["fokontany"]["pcode"] == fokontany
    assert admin["boundary_version"] == "cod-ab-mdg, adapté · 2026-06-10"


def notes_said(result: dict):
    notes = result["structuredContent"]["notes"]
    assert any("moto" in n for n in notes) or "moto" in text(result)


def test_every_question_has_a_scenario():
    tested = {
        m.args[0]
        for f in globals().values()
        if callable(f)
        for m in getattr(f, "pytestmark", [])
        if m.name == "scenario"
    }
    assert tested == set(QUESTIONS)


@pytest.mark.scenario("S01")
def test_s01_fokontany_and_time_from_analakely(agent):
    code = agent("resolve_code", code=CODE)
    chain_ok(code["structuredContent"]["admin"], "MG11101006", "MG11101006010")
    assert "Fokontany Ambohimanarina" in text(code)
    place = agent("find_landmark", query="Analakely", max_candidates=3)
    first = place["structuredContent"]["candidates"][0]
    trip = agent("route", origin=first["ref_id"], destination=CODE, profile="car")
    assert trip["structuredContent"]["duration_s"] > 0
    notes_said(trip)


@pytest.mark.scenario("S02")
def test_s02_round_grouped_by_commune(agent):
    start = agent("find_landmark", query="Ankorondrano", max_candidates=1)
    begin = start["structuredContent"]["candidates"][0]
    assert begin["name"] == "EPP Ankorondrano"
    stops = agent.replay.calls[1]["params"]["stops"]
    trip = agent(
        "plan_trip", start=begin["ref_id"], stops=stops, profile="car", group_by_commune=True
    )
    assert agent.replay.params[1]["group_by_commune"] is True
    visited = [s for s in trip["structuredContent"]["stops"] if s["stop"] is not None]
    assert sorted(s["place"]["code"] for s in visited) == sorted(stops)
    runs = [s["commune"]["pcode"] for s in visited]
    assert len([i for i in range(len(runs)) if i == 0 or runs[i] != runs[i - 1]]) == 3
    notes_said(trip)


@pytest.mark.scenario("S03")
def test_s03_kyc_asks_then_zones(agent):
    found = agent("find_landmark", query="Ambohimanarina, près de l'église FJKM")
    out = found["structuredContent"]
    pcodes = {p for a in out["interpreted"]["area_candidates"] for p in a["pcodes"]}
    assert {"MG11101006010", "MG11103010005"} <= pcodes
    assert out["question"], "two Fokontany share the name: the person is asked"
    church = next(c for c in out["candidates"] if c["admin"]["commune"]["pcode"] == "MG11101006")
    zone = agent(
        "zone_around", lat=church["lat"], lng=church["lng"], relation=out["interpreted"]["relation"]
    )
    z = zone["structuredContent"]
    assert z["pick_url"].startswith("https://adiresy.mg/pick?near=")
    assert z["verified_codes"] == ["101-ARR6-50420"]
    assert "pick_url" in text(zone) or z["pick_url"] in text(zone)


@pytest.mark.scenario("S04")
def test_s04_survey_form_from_a_position(agent):
    here = agent("locate_point", lat=-18.9137, lng=47.5361)
    chain_ok(here["structuredContent"]["admin"], "MG11101004", "MG11101004020")
    assert "Fokontany Ambanidia, Commune 4e Arrondissement" in text(here)


@pytest.mark.scenario("S05")
def test_s05_a_short_code_is_never_completed(agent):
    missing = agent("resolve_code", code="101-ARR6-5041")
    # The MCP refuses it before asking the API, and offers no code instead.
    assert missing["isError"] is True and "never complete it" in text(missing)
    assert "50418" not in json.dumps(missing)
    agent.replay.skip()
    # Only once the person gives the full code.
    full = agent("resolve_code", code=CODE)
    assert full["structuredContent"]["code"] == CODE


@pytest.mark.scenario("S06")
def test_s06_malagasy_directions_from_the_market(agent):
    market = agent(
        "find_landmark", query="marché", near_lat=-18.89, near_lng=47.51, max_candidates=1
    )
    first = market["structuredContent"]["candidates"][0]
    assert first["name"] == "Tsena Ambohimanarina"
    told = agent("describe_address", code=CODE, lang="mg")
    assert told["structuredContent"]["draft"] is True and told["structuredContent"]["sentence"]
    walk = agent("route", origin=first["ref_id"], destination=CODE, profile="foot")
    assert all(s["instruction_mg"] for s in walk["structuredContent"]["steps"])
    notes_said(walk)


@pytest.mark.scenario("S07")
def test_s07_meeting_point_between_two(agent):
    place = agent("find_landmark", query="Analakely", max_candidates=1)
    a = place["structuredContent"]["candidates"][0]["ref_id"]
    meet = agent("suggest_meeting_point", a=a, b=CODE)
    spots = meet["structuredContent"]["candidates"]
    assert 1 <= len(spots) <= 3 and all(s["code"]["url"] for s in spots)
    notes_said(meet)


@pytest.mark.scenario("S08")
def test_s08_minutes_after_the_church_coming_from_the_market(agent):
    found = agent(
        "find_landmark",
        query="J'habite à 5 minutes à pied après l'église FJKM en venant du marché.",
    )
    out = found["structuredContent"]
    travel = out["interpreted"]["travel"]
    assert (travel["minutes"], travel["profile"]) == (5, "foot")
    church = next(c for c in out["candidates"] if c["admin"]["commune"]["pcode"] == "MG11101006")
    params = out["interpreted"]["zone_params"]
    zone = agent(
        "zone_around",
        lat=church["lat"],
        lng=church["lng"],
        relation=params["relation"],
        minutes=params["minutes"],
        profile=params["profile"],
        coming_from=params["coming_from"],
    )
    z = zone["structuredContent"]
    assert z["kind"] == "stretch" and z["pick_url"]
    assert agent.replay.params[1]["from"] == "-18.888,47.512"
