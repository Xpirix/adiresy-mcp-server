# Adiresy MCP server

An [MCP](https://modelcontextprotocol.io) server that lets an AI assistant find
places in Madagascar the way people describe them, and turn them into
[Adiresy](https://adiresy.mg) building codes.

Most buildings in Madagascar have no street address. People say « Ambohimanarina,
près de l'église FJKM » or « à 5 minutes à pied du marché ». Adiresy gives every
building a short code such as `101-ARR6-50418` (District, Commune, building
serial). This server is the bridge between the two. An assistant can:

- read a code and say where it is: Region, District, Commune and Fokontany, with
  a sentence a person can follow (« Fokontany Anjanahary IIn, 180 m à l'est de
  l'arrêt Anjanahary Gerichard »);
- go from someone's words to a landmark, ask which one when several fit, and
  draw the zone around it;
- let the person tap their own building on a map, instead of guessing it;
- plan routes, delivery rounds and meeting points, with directions given by
  landmark and kind of road rather than street name.

The server calls the Adiresy API and holds no data of its own, so you need an
Adiresy API key.

## What people ask

Each prompt below shows what the assistant gets back from the tools, from real
data. People ask in French, Malagasy or English, and the assistant answers in
the same language.

### A seller with a customer's code

> Une cliente m'envoie 101-5EAR-01135. C'est où, et je mets combien de temps
> depuis le marché d'Analakely en voiture ?

`resolve_code`, `find_landmark` and `route`. The building is in Fokontany
Anjanahary IIn, 5e Arrondissement, Antananarivo: « 180 m à l'est de l'arrêt
Anjanahary Gerichard, à 190 m à l'est de la N 3 ». From the Analakely market it is
about 5 minutes by car (3 km), with steps such as « Près d'EPP Soarano, tournez à
droite sur la route de quartier ». The assistant adds that car times stand in
for a motorbike and are estimates.

### A survey team in the field

> I'm at -18.9137, 47.5361. Which Commune and Fokontany do I put on the form?

`locate_point`. Fokontany Antsahabe Ankorahotra Ankazoto (MG11101002003),
Commune 2e Arrondissement, District Antananarivo-Renivohitra, Region
Analamanga, with the boundary version, the code of the building at that point
(101-2EAR-28106) and a landmark to check it by: EPP Ampasanisadoda, 60 m to the
south-east.

### Someone who describes where they live

> J'habite près de la Poste Antaninarenina.

`find_landmark`, then `zone_around`. The assistant finds the post office in
1er Arrondissement, shows the zone around it on the map, and sends the person a
link to tap their own building. It never picks a house from words. When several
places fit, it asks which one.

### Directions for someone's mother, in Malagasy

> Explique en malgache à ma mère comment aller au 101-5EAR-01135 depuis
> Analakely.

`describe_address` with `lang=mg` and `route`. Every step comes in Malagasy too:
« Eo akaikin'ny EPP Soarano, mivilia ankavanana amin'ny lalana an-tanàna ». The
Malagasy wording is still being checked, and the assistant says so.

### A courier and a customer

> Propose un point de rendez-vous connu entre Analakely et 101-5EAR-01135.

`suggest_meeting_point`. Up to three public places between the two, each with
the minutes from both sides, its Fokontany and a code to share: here Centre
Médical de Tsiazotafo, 3 minutes from each.

### A delivery round

> Voici mes livraisons de demain : 101-1ERA-24546, 101-5EAR-01135 et
> 101-2EAR-28106. Regroupe-les par Commune et donne-moi un ordre de passage
> depuis Analakely.

`plan_trip` with `group_by_commune`. 1er, then 2e, then 5e Arrondissement:
12 minutes by car for the round, with the time each stop is reached. It takes
up to 25 stops.

### A code that is one digit short

> Mon code c'est 101-5EAR-0113, vous trouvez ma maison ?

`resolve_code` refuses it. The assistant asks the person to read the code again
or to tap their building, and never completes it into a code that exists.

## Tools

| Tool | What it does |
| --- | --- |
| `resolve_code` | A code (or its adiresy.mg link) to its place, admin chain and nearby landmarks |
| `locate_point` | A position to its Fokontany, Commune and nearest codes |
| `search` | Names of places, areas, businesses and codes |
| `find_landmark` | Someone's words to candidate landmarks; asks a question when they are ambiguous |
| `zone_around` | The zone around a landmark, following « après », « en venant de » or a travel time |
| `describe_address` | The sentence to write on a form, in French or Malagasy |
| `describe_area` | A Fokontany, Commune, District or Region in a few lines |
| `route` | Directions between two places, in local wording |
| `plan_trip` | The order to visit up to 25 stops, optionally Commune by Commune |
| `travel_times` | Times between several starts and ends |
| `suggest_meeting_point` | A public place that suits two people |
| `send_feedback` | A local name, a missing landmark or a wrong place, after the person confirms it |
| `read_resource` | The admin hierarchy, the code format and the landmark kinds, for clients without resources |

Two more tools are only for the map: `pick_building` (the building the person
tapped) and `map_tile` (basemap tiles for hosts whose sandbox blocks the site).

The server's instructions tell the assistant to ask rather than guess, never to
complete a partial code, and to say that travel times are estimates. There is
no motorbike profile yet: car times stand in for it.

### The map

In hosts that support [MCP Apps](https://github.com/modelcontextprotocol/ext-apps),
`resolve_code`, `find_landmark`, `zone_around` and the route tools show a map in
the chat (`ui://adiresy/map`). Hosts without it get text and links.

## Use it

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12.

### With Claude desktop (or any stdio client)

```bash
git clone https://github.com/Xpirix/adiresy-mcp-server
cd adiresy-mcp-server
cp .env.example .env.local   # then put your key in it
make widget                  # optional: the in-chat map (needs Node 22)
```

Add to `claude_desktop_config.json`, under `mcpServers`:

```json
"adiresy": {
  "command": "/bin/sh",
  "args": ["/path/to/adiresy-mcp-server/scripts/claude-desktop-local.sh"]
}
```

The script reads the key from `.env.local`, so the config file holds no secret.
Restart Claude desktop after editing it.

### Over HTTP

```bash
ADIRESY_API_KEY=... uv run adiresy-mcp
```

This serves Streamable HTTP at `http://127.0.0.1:8765/mcp`. Clients can also
send their own key in the `X-Adiresy-Key` header, which is what a shared
deployment does: each caller uses their own key.

### Settings

| Variable | Default | |
| --- | --- | --- |
| `ADIRESY_API_KEY` | none | Key used when a request carries none (stdio) |
| `API_INTERNAL_URL` | `http://127.0.0.1:8000` | The Adiresy API |
| `PUBLIC_SITE_URL` | `https://adiresy.mg` | Links in answers, the pick page and map tiles |
| `MCP_HOST`, `MCP_PORT` | `127.0.0.1`, `8765` | Where the HTTP server listens |
| `MCP_ALLOWED_HOSTS` | adiresy.mg and loopback | Host headers accepted (DNS rebinding protection) |
| `MCP_API_TIMEOUT_S` | `10` | API timeout |
| `ADIRESY_MCP_WIDGET` | `src/adiresy_mcp/static/map.html` | The built map |

## Develop

```bash
make test       # contract and scenario tests, against a mocked API
make lint       # ruff, and the widget's typecheck
make test-e2e   # against a running Adiresy API, with the key in .env.local
```

`tests/scenarios/` holds real questions (a courier, a bank checking an address,
a survey team) and the API answers recorded for them. The scenario tests replay
them through the tools, so a change in what the server asks the API, or in what
it tells the person, shows up as a failing test.

## Data

Answers come from the Adiresy API, which credits its sources in every response.
Landmark names come partly from © OpenStreetMap contributors (ODbL); the map
uses © MapTiler and © OpenStreetMap contributors. Keep these credits when you
show the results.

## Licence

MIT. See [LICENSE](LICENSE).
