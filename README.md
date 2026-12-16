# Adiresy MCP server

An [MCP](https://modelcontextprotocol.io) server that lets an AI assistant find
places in Madagascar the way people describe them, and turn them into
[Adiresy](https://adiresy.mg) building codes.

Most buildings in Madagascar have no street address. People say « Ambohimanarina,
près de l'église FJKM » or « à 5 minutes à pied du marché ». Adiresy gives every
building a short code such as `101-5EAR-01135` (District, Commune, building
serial). With this server, an assistant can read a code and say where it is,
go from someone's words to a landmark and the zone around it, let the person
tap their own building on a map, and plan routes and delivery rounds with
directions given by landmark and kind of road.

[![M8ven Score](https://m8ven.ai/badge/mcp/xpirix-adiresy-mcp-server-v27usz?v=c5556747b692db5eabca8e1257c45697)](https://m8ven.ai/mcp/xpirix-adiresy-mcp-server-v27usz?s=readme)

## Connect

The server runs at:

```text
https://adiresy.mg/mcp
```

It needs an Adiresy API key: create one at
[adiresy.mg/dashboard/keys/new](https://adiresy.mg/dashboard/keys/new) (sign in
with Google or GitHub). Send it in the `X-Adiresy-Key` header, or as
`Authorization: Bearer <key>`. Each person uses their own key.

### Claude desktop

Settings > Developer > Edit Config, then add under `mcpServers` (needs
[Node.js](https://nodejs.org), for `mcp-remote`):

```json
"adiresy": {
  "command": "npx",
  "args": [
    "-y", "mcp-remote", "https://adiresy.mg/mcp",
    "--header", "X-Adiresy-Key:${ADIRESY_KEY}"
  ],
  "env": { "ADIRESY_KEY": "your key" }
}
```

Restart Claude desktop.

### Claude Code

```bash
claude mcp add --transport http adiresy https://adiresy.mg/mcp --header "X-Adiresy-Key: your key"
```

### VS Code

In `.vscode/mcp.json` (VS Code asks for the key once and keeps it):

```json
{
  "inputs": [
    { "type": "promptString", "id": "adiresy-key", "description": "Adiresy API key", "password": true }
  ],
  "servers": {
    "adiresy": {
      "type": "http",
      "url": "https://adiresy.mg/mcp",
      "headers": { "X-Adiresy-Key": "${input:adiresy-key}" }
    }
  }
}
```

### Cursor

In `~/.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "adiresy": {
      "url": "https://adiresy.mg/mcp",
      "headers": { "X-Adiresy-Key": "your key" }
    }
  }
}
```

### Other assistants

Any MCP client that speaks Streamable HTTP and can send a header works. Custom
connectors on claude.ai need OAuth, which this server does not offer yet: use
Claude desktop or Claude Code there.

## Example prompts

Ask in French, Malagasy or English; the assistant answers in the same language.

### Codes and addresses

- "What's the code of the building at -18.9137, 47.5361?"
- « Mon code c'est 101-5EAR-0113, tu trouves ma maison ? »
- « Quelqu'un m'envoie 101-5EAR-01135. C'est où ? »
- « Écris l'adresse de 101-1ERA-24546 comme sur un formulaire de banque. »
- « adiresy.mg/101-2EAR-28106 : c'est près de quoi ? »

### Landmarks and where people live

- « J'habite derrière la Poste Antaninarenina. Quel est mon code ? »
- « C'est en face de la pharmacie, à côté du terminus d'Ankorondrano. »
- « J'habite à 5 minutes à pied après l'église FJKM en venant du marché. »
- "A customer wrote 'Ambohimanarina, près de l'église FJKM'. Which Fokontany could that be?"
- « Montre-moi les bâtiments autour de l'EPP Ampasanisadoda et envoie le lien pour choisir le mien. »
- « Il y a une boulangerie près du stade de Mahamasina ? »

### Areas

- « Décris le Fokontany Anjanahary IIn : bâtiments, repères, types de routes. »
- « Dans quelle Commune et quel District se trouve Ambohimangakely ? »
- "I'm at -21.4527, 47.0857. What do I write on the survey form for Commune and Fokontany?"
- « Quelles abréviations de Commune existent dans le District d'Antsirabe I ? »
- « C'est quoi le format d'un code Adiresy ? »

### Routes and deliveries

- « Combien de temps en voiture entre le marché d'Analakely et 101-5EAR-01135 ? »
- « Voici mes 12 livraisons de demain. Regroupe-les par Commune et donne-moi l'ordre depuis Ankorondrano. »
- « Explique en malgache à ma mère comment aller au 101-5EAR-01135 à pied depuis Analakely. »
- « Propose un point de rendez-vous connu entre moi à Ivandry et le livreur à 101-1ERA-24546. »
- "My drivers are at Analakely, Ivandry and Ambohijatovo. Who gets to 101-2EAR-28106 first?"
- « Le marché de Mahamasina, c'est à combien de minutes à pied de l'Hôtel de Ville ? »

### Improving the map

- « Ici tout le monde appelle cette pharmacie "Fanafody Mena". Tu peux l'ajouter ? »
- « Le repère "Arrêt Besarety" est mal placé, il est de l'autre côté de la route. »

The assistant asks when several places fit, sends a link for the person to tap
their own building instead of guessing it, never completes a partial code, and
says that travel times are estimates (there is no motorbike profile: car times
stand in for it). Malagasy wording marked as a draft is still being checked.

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

In hosts that support [MCP Apps](https://github.com/modelcontextprotocol/ext-apps),
`resolve_code`, `find_landmark`, `zone_around` and the route tools show a map in
the chat (`ui://adiresy/map`). Hosts without it get text and links.

## Development

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12; Node 22 for the map.

```bash
git clone https://github.com/Xpirix/adiresy-mcp-server
cd adiresy-mcp-server
cp .env.example .env.local   # then put your key in it
make widget                  # builds the in-chat map
```

### Run it locally

Over stdio, for Claude desktop: add this under `mcpServers` in
`claude_desktop_config.json`, then restart the app. The script reads the key
from `.env.local`, so the config file holds no secret.

```json
"adiresy-local": {
  "command": "/bin/sh",
  "args": ["/path/to/adiresy-mcp-server/scripts/claude-desktop-local.sh"]
}
```

Over HTTP, at `http://127.0.0.1:8765/mcp`:

```bash
ADIRESY_API_KEY=... uv run adiresy-mcp
```

Without `API_INTERNAL_URL`, it calls an Adiresy API on `http://127.0.0.1:8000`.
Point it at another one with:

| Variable | Default | |
| --- | --- | --- |
| `ADIRESY_API_KEY` | none | Key used when a request carries none (stdio) |
| `API_INTERNAL_URL` | `http://127.0.0.1:8000` | The Adiresy API |
| `PUBLIC_SITE_URL` | `https://adiresy.mg` | Links in answers, the pick page and map tiles |
| `MCP_HOST`, `MCP_PORT` | `127.0.0.1`, `8765` | Where the HTTP server listens |
| `MCP_ALLOWED_HOSTS` | adiresy.mg and loopback | Host headers accepted (DNS rebinding protection) |
| `MCP_API_TIMEOUT_S` | `10` | API timeout |
| `ADIRESY_MCP_WIDGET` | `src/adiresy_mcp/static/map.html` | The built map |

### Tests

```bash
make test       # contract and scenario tests, against a mocked API
make lint       # ruff, and the widget's typecheck
make test-e2e   # against a running Adiresy API, with the key in .env.local
```

`tests/scenarios/` holds questions from a courier, a bank, a survey team and
residents, with the API answers recorded for them. The scenario tests replay
them through the tools, so a change in what the server asks the API, or in what
it tells the person, shows up as a failing test.

## Data

Answers come from the Adiresy API, which credits its sources in every response.
Landmark names come partly from © OpenStreetMap contributors (ODbL); the map
uses © MapTiler and © OpenStreetMap contributors. Keep these credits when you
show the results.

## Licence

MIT. See [LICENSE](LICENSE).
