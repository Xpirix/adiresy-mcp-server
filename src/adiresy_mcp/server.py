"""The Adiresy MCP server (spec E): tools, resources and instructions. Each
tool validates its input, calls the Adiresy API with the caller's key, and
returns structured content plus a short text block for clients that only
read text. All logic stays in the API; this service holds no data."""

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from . import __version__, resources, widget
from .common import caller_key as _key  # noqa: F401 - kept for the stdio key test
from .config import Settings
from .tools import addresses, landmarks, routes, search

INSTRUCTIONS = """\
Adiresy gives every building in Madagascar a code like 101-ARR6-50418 (District \
code, Commune abbreviation, building serial) and finds places from the words people \
use. Places are organised as Region > District > Commune > Fokontany; write these \
words with a capital letter.

Finding where someone lives or is (bank forms, deliveries, surveys):
1. find_landmark with their words (« Ambohimanarina, près de l'église FJKM »).
2. If several areas or landmarks fit, ask the question the tool gives. Never choose \
for the person.
3. zone_around the chosen landmark, with the relation they used.
4. The person picks their own building: send them the pick_url, or ask them to \
share their location and use locate_point. Never pick a house from words.
5. resolve_code on the code they chose; describe_address gives the sentence to \
write on a form.

Direction and time phrases (« après l'église en venant d'Analakely », « à 5 minutes \
à pied du marché »): find_landmark reads them and returns zone_params; pass them to \
zone_around, which then follows the road or the travel time instead of a circle.

Routes: route gives directions in local wording, plan_trip orders a delivery \
round, travel_times compares times, suggest_meeting_point finds a public place \
between two people. There is no motorbike profile: car times stand in for it, and \
every time is an estimate; say so.

Rules: only use codes these tools return, never make one up or complete one. \
Codes never change. Share each code with its adiresy.mg link. Directions use \
landmarks and kinds of road, not street names. Flood and landslide levels are for \
the whole Fokontany, not the building. Malagasy wording marked draft is still \
being checked. Landmark names come partly from OpenStreetMap contributors: credit \
them when you list places. Use send_feedback only for something the person \
confirmed, after asking them."""


def build_app(settings: Settings | None = None):
    """The Streamable HTTP app: stateless JSON responses at /mcp, answering
    only to the allowed hosts (DNS rebinding protection)."""
    settings = settings or Settings.from_env()
    return build_server(settings).streamable_http_app(
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=settings.allowed_hosts,
            allowed_origins=[settings.site_url],
        ),
        host=settings.host,
    )


def build_server(settings: Settings | None = None) -> MCPServer:
    settings = settings or Settings.from_env()
    apps = widget.build_apps(settings)
    server = MCPServer(
        "Adiresy",
        instructions=INSTRUCTIONS,
        website_url=settings.site_url,
        version=__version__,
        extensions=[apps] if apps else None,
    )
    ui = widget.ui_meta(apps)
    addresses.register(server, settings, ui)
    landmarks.register(server, settings, ui)
    routes.register(server, settings, ui)
    search.register(server, settings)
    resources.register(server, settings)
    return server
