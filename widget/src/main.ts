/**
 * The Adiresy map inside MCP Apps hosts (ui://adiresy/map).
 *
 * One page for four tools: resolve_code (a building), locate_point (a point
 * and the buildings around it), find_landmark (numbered candidates) and
 * zone_around (a zone where the person taps their own building). Picking
 * sends a message to the conversation; the page never guesses a building.
 *
 * Leaflet with raster tiles, not MapLibre: hosts sandbox the page with a CSP
 * that has no worker-src, and MapLibre needs blob workers. Tiles come through
 * the site's /api/basemap proxy; all data comes through tool calls.
 */
import {
  App,
  applyHostFonts,
  applyHostStyleVariables,
  type McpUiHostContext,
} from '@modelcontextprotocol/ext-apps'
import L from 'leaflet'

import type {
  Admin,
  Candidate,
  Code,
  CodeResult,
  LandmarkResult,
  MeetingResult,
  Notes,
  Picked,
  Place,
  PointResult,
  RouteResult,
  Shapes,
  TripResult,
  ZoneResult,
} from './types'

// Filled in by the MCP server when it serves the page (widget.SITE_PLACEHOLDER).
const SITE = '__ADIRESY_SITE__'
// A position at least this precise picks a building; the site's map uses the same.
const LOCATE_ACCURACY_M = 65
const LOCATE_TIMEOUT_MS = 20000
const MADAGASCAR: L.LatLngExpression = [-18.9, 47.52]

type Theme = 'light' | 'dark'
type Picking = { codes: Code[]; pickUrl: string | null; center: L.LatLng }

const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches

// ── DOM helpers: every text from the API goes through textContent ────────────

type Child = Node | string | null | undefined | false
function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attrs: Record<string, string> = {},
  ...children: Child[]
): HTMLElementTagNameMap[K] {
  const el = document.createElement(tag)
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v)
  for (const c of children) if (c) el.append(c)
  return el
}

function fill(el: HTMLElement, ...children: Child[]) {
  el.replaceChildren(...children.filter((c): c is Node | string => Boolean(c)))
}

function codeNode(code: string, size: 'lg' | 'sm' = 'sm'): HTMLElement {
  const [district, commune, ...rest] = code.split('-')
  return h(
    'span',
    { class: `code code-${size}`, 'aria-label': code },
    h('span', { class: 'seg-d', 'aria-hidden': 'true' }, district),
    h('span', { class: 'dash', 'aria-hidden': 'true' }, '-'),
    h('span', { class: 'seg-c', 'aria-hidden': 'true' }, commune ?? ''),
    h('span', { class: 'dash', 'aria-hidden': 'true' }, '-'),
    h('span', { class: 'seg-s', 'aria-hidden': 'true' }, rest.join('-')),
  )
}

function place(admin: Admin | null | undefined): string {
  if (!admin) return ''
  return [
    admin.fokontany && `Fokontany ${admin.fokontany.name}`,
    admin.commune && `Commune ${admin.commune.name}`,
  ]
    .filter(Boolean)
    .join(', ')
}

function metres(m: number | null | undefined): string {
  if (m == null) return ''
  return m < 1000 ? `${Math.round(m)} m` : `${(m / 1000).toFixed(1).replace('.', ',')} km`
}

// ── Map ──────────────────────────────────────────────────────────────────────

const panel = document.getElementById('panel') as HTMLElement
const status = document.getElementById('status') as HTMLElement
const root = document.getElementById('app') as HTMLElement

const map = L.map('map', {
  zoomControl: true,
  zoomAnimation: !reduceMotion,
  fadeAnimation: !reduceMotion,
  markerZoomAnimation: !reduceMotion,
}).setView(MADAGASCAR, 6)
map.attributionControl.setPrefix(false)

// Tiles load straight from the site. Some hosts keep the page from reaching
// it (Claude's sandbox cannot load localhost, a host may drop the domain from
// the CSP): after the first tile fails, every tile comes through the map_tile
// tool instead, which the host relays to the server.
let tilesViaTool = false

class BasemapTiles extends L.TileLayer {
  protected createTile(coords: L.Coords, done: L.DoneCallback): HTMLElement {
    if (!tilesViaTool) return super.createTile(coords, done)
    const img = document.createElement('img')
    img.alt = ''
    img.setAttribute('role', 'presentation')
    const args = { theme, z: coords.z, x: coords.x, y: coords.y }
    app
      .callServerTool({ name: 'map_tile', arguments: args })
      .then((res) => {
        const part = res.content?.find((c) => c.type === 'image')
        if (res.isError || !part || part.type !== 'image') throw new Error('tile')
        img.onload = () => done(undefined, img)
        img.onerror = () => done(new Error('tile'), img)
        img.src = `data:${part.mimeType};base64,${part.data}`
      })
      .catch((err: unknown) => done(err instanceof Error ? err : new Error('tile'), img))
    return img
  }
}

let theme: Theme = 'light'
let tiles: L.TileLayer | null = null
function setTheme(next: Theme) {
  theme = next
  document.documentElement.dataset.theme = next
  tiles?.remove()
  const layer = new BasemapTiles(`${SITE}/api/basemap/${next}/{z}/{x}/{y}`, {
    maxZoom: 19,
    attribution: '© MapTiler © contributeurs OpenStreetMap',
  })
  layer.on('tileerror', () => {
    if (tilesViaTool) return
    tilesViaTool = true
    layer.redraw()
  })
  tiles = layer.addTo(map)
}

const shapes = L.featureGroup().addTo(map)
const marks = L.featureGroup().addTo(map)
const chosen = L.featureGroup().addTo(map)

function css(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim()
}

function show(bounds: L.LatLngBounds | L.LatLng, zoom = 18) {
  const opts = { animate: !reduceMotion }
  if (bounds instanceof L.LatLngBounds) map.fitBounds(bounds, { ...opts, padding: [24, 24], maxZoom: zoom })
  else map.setView(bounds, zoom, opts)
}

function drawOutline(outline: GeoJSON.Geometry | null | undefined) {
  if (!outline) return
  L.geoJSON(outline as GeoJSON.GeoJsonObject, {
    interactive: false,
    style: { color: css('--brand'), weight: 2, dashArray: '6 5', fill: false },
  }).addTo(shapes)
}

function drawBuilding(footprint: GeoJSON.Polygon | null | undefined, at: L.LatLng | null) {
  chosen.clearLayers()
  const color = css('--highlight')
  if (footprint) {
    L.geoJSON(footprint, {
      interactive: false,
      style: { color, weight: 3, fillColor: color, fillOpacity: 0.35 },
    }).addTo(chosen)
  } else if (at) {
    L.circleMarker(at, { radius: 9, color, weight: 3, fillOpacity: 0.35, interactive: false }).addTo(chosen)
  }
}

function codeDots(codes: Code[], onPick: (c: Code) => void) {
  const color = css('--brand')
  for (const c of codes) {
    if (c.lat == null || c.lng == null) continue
    L.circleMarker([c.lat, c.lng], { radius: 5, color, weight: 2, fillColor: color, fillOpacity: 0.6 })
      .bindTooltip(c.code, { direction: 'top' })
      .on('click', (e) => {
        L.DomEvent.stopPropagation(e)
        onPick(c)
      })
      .addTo(marks)
  }
}

// ── The app bridge ───────────────────────────────────────────────────────────

const app = new App({ name: 'Adiresy map', version: '0.1.0' }, {}, { autoResize: true })

function say(text: string) {
  status.textContent = text
}

async function callTool<T>(name: string, args: Record<string, unknown>): Promise<T | null> {
  try {
    const res = await app.callServerTool({ name, arguments: args })
    if (res.isError) return null
    return (res.structuredContent ?? null) as T | null
  } catch {
    return null
  }
}

async function openLink(url: string) {
  try {
    await app.openLink({ url })
  } catch {
    say(`Ouvrez ce lien : ${url}`)
  }
}

function linkButton(label: string, url: string): HTMLButtonElement {
  const b = h('button', { type: 'button', class: 'btn btn-ghost' }, label)
  b.addEventListener('click', () => void openLink(url))
  return b
}

// ── Picking a building (zone_around, locate_point) ───────────────────────────

let picking: Picking | null = null
let current: { code: string; button: HTMLButtonElement } | null = null
const sent = new Set<string>()

// The button keeps its width, so the next one does not slide under the pointer.
function markChosen(button: HTMLButtonElement) {
  button.style.minWidth = `${button.offsetWidth}px`
  button.textContent = 'Choisi'
  button.disabled = true
}

async function choose(code: string, url: string) {
  if (sent.has(code)) return
  const text = `Mon bâtiment : ${code} (${url})`
  try {
    const res = await app.sendMessage({ role: 'user', content: [{ type: 'text', text }] })
    if (res.isError) throw new Error('refused')
  } catch {
    // A host that cannot post a message still passes the pick to the model.
    try {
      await app.updateModelContext({
        content: [{ type: 'text', text: `The person picked ${code} (${url}) on the map.` }],
      })
    } catch {
      say(`Donnez ce code dans la conversation : ${code}`)
      return
    }
  }
  sent.add(code)
  if (current?.code === code) markChosen(current.button)
  say(`${code} envoyé.`)
}

function selectedCard(p: Picked) {
  const box = document.getElementById('selected') as HTMLElement
  fill(box)
  current = null
  if (!p.code || !p.url) {
    box.append(h('p', { class: 'muted' }, 'Pas de bâtiment ici. Touchez un bâtiment.'))
    return
  }
  const url = p.url
  const code = p.code
  const done = sent.has(code)
  const pick = h('button', { type: 'button', class: 'btn btn-primary' }, done ? 'Choisi' : 'Choisir ce bâtiment')
  pick.disabled = done
  pick.addEventListener('click', () => void choose(code, url))
  current = { code, button: pick }
  box.append(
    h(
      'div',
      { class: 'card' },
      h('div', { class: 'card-head' }, codeNode(code, 'lg'), p.is_verified && h('span', { class: 'badge' }, 'Vérifiée')),
      p.fokontany && h('p', { class: 'muted' }, `Fokontany ${p.fokontany}`),
      h('div', { class: 'actions' }, pick, linkButton('Voir sur adiresy.mg', url)),
    ),
  )
  for (const row of panel.querySelectorAll<HTMLButtonElement>('[data-code]')) {
    row.setAttribute('aria-pressed', String(row.dataset.code === code))
  }
}

async function pickAt(latlng: L.LatLng) {
  say('Recherche du bâtiment…')
  const p = await callTool<Picked>('pick_building', { lat: latlng.lat, lng: latlng.lng })
  if (!p) {
    say('Le bâtiment ne s’est pas chargé. Réessayez.')
    return
  }
  say(p.code ? `${p.code} sélectionné.` : 'Pas de bâtiment ici.')
  drawBuilding(p.footprint, p.lat != null && p.lng != null ? L.latLng(p.lat, p.lng) : latlng)
  selectedCard(p)
}

async function pickCode(c: Code) {
  if (c.lat == null || c.lng == null) return
  await pickAt(L.latLng(c.lat, c.lng))
}

map.on('click', (e: L.LeafletMouseEvent) => {
  if (picking) void pickAt(e.latlng)
})

// « Me localiser »: watchPosition, because the first fix is often coarse or
// a transient POSITION_UNAVAILABLE (the site's LocateMeButton does the same).
function locateButton(): HTMLButtonElement | null {
  if (!('geolocation' in navigator)) return null
  const b = h('button', { type: 'button', class: 'btn btn-ghost' }, 'Me localiser')
  b.addEventListener('click', () => {
    b.disabled = true
    say('Localisation en cours…')
    let done = false
    const stop = (id: number, message?: string) => {
      done = true
      navigator.geolocation.clearWatch(id)
      b.disabled = false
      if (message) say(message)
    }
    const id = navigator.geolocation.watchPosition(
      (pos) => {
        if (done || pos.coords.accuracy > LOCATE_ACCURACY_M) return
        stop(id)
        const at = L.latLng(pos.coords.latitude, pos.coords.longitude)
        show(at, 18)
        void pickAt(at)
      },
      (err) => {
        if (err.code === err.PERMISSION_DENIED) stop(id, 'La localisation n’est pas permise ici. Touchez votre bâtiment sur la carte.')
      },
      { enableHighAccuracy: true, maximumAge: 0 },
    )
    setTimeout(() => {
      if (!done) stop(id, 'Position trop imprécise. Touchez votre bâtiment sur la carte.')
    }, LOCATE_TIMEOUT_MS)
  })
  return b
}

function codeList(codes: Code[]): HTMLElement {
  const list = h('ul', { class: 'rows', 'aria-label': 'Bâtiments proches' })
  for (const c of codes) {
    const row = h(
      'button',
      { type: 'button', class: 'row', 'data-code': c.code, 'aria-pressed': 'false' },
      codeNode(c.code),
      h('span', { class: 'muted tabular' }, metres(c.distance_m)),
    )
    row.addEventListener('click', () => void pickCode(c))
    list.append(h('li', {}, row))
  }
  return list
}

function pickingPanel(title: string, detail: string, p: Picking) {
  picking = p
  const tools = h('div', { class: 'actions' }, locateButton(), p.pickUrl && linkButton('Ouvrir sur adiresy.mg', p.pickUrl))
  fill(panel, 
    h('h1', {}, title),
    detail && h('p', { class: 'muted' }, detail),
    h('p', {}, 'Touchez votre bâtiment sur la carte, ou choisissez-le dans la liste.'),
    h('div', { id: 'selected' }),
    p.codes.length ? codeList(p.codes) : h('p', { class: 'muted' }, 'Aucun bâtiment dans cette zone.'),
    tools,
  )
  codeDots(p.codes, (c) => void pickCode(c))
}

// ── Views ────────────────────────────────────────────────────────────────────

function reset() {
  shapes.clearLayers()
  marks.clearLayers()
  chosen.clearLayers()
  picking = null
  current = null
  root.removeAttribute('aria-busy')
}

async function outlineFor(fokontany: string | undefined, code?: string) {
  if (!fokontany && !code) return
  const s = await callTool<Shapes>('map_shapes', { code: code ?? null, fokontany: fokontany ?? null })
  if (!s) return
  drawOutline(s.outline)
  if (code && s.footprint) {
    drawBuilding(s.footprint, null)
    show(L.geoJSON(s.footprint).getBounds(), 18)
  }
}

function viewCode(r: CodeResult) {
  reset()
  const at = r.lat != null && r.lng != null ? L.latLng(r.lat, r.lng) : null
  if (at) {
    drawBuilding(null, at)
    show(at, 18)
  }
  fill(panel, 
    h('div', { class: 'card-head' }, h('h1', {}, codeNode(r.code, 'lg')), r.is_verified && h('span', { class: 'badge' }, 'Vérifiée')),
    h('p', { class: 'muted' }, place(r.admin)),
    r.sentence_fr && h('p', {}, r.sentence_fr),
    h('div', { class: 'actions' }, linkButton('Voir sur adiresy.mg', r.url)),
  )
  void outlineFor(r.admin.fokontany?.pcode, r.code)
}

function viewPoint(r: PointResult, at: L.LatLng | null) {
  reset()
  if (!r.in_madagascar) {
    fill(panel, h('h1', {}, 'Hors zone'), h('p', {}, 'Ce point est hors de Madagascar.'))
    return
  }
  if (at) {
    L.circleMarker(at, { radius: 7, color: css('--foreground'), weight: 2, fillOpacity: 0.9, interactive: false }).addTo(marks)
    show(at, 18)
  }
  pickingPanel('Votre bâtiment', place(r.admin), { codes: r.codes, pickUrl: null, center: at ?? map.getCenter() })
  void outlineFor(r.admin.fokontany?.pcode)
}

const ZONE_HINTS: Record<string, string> = {
  add_origin: 'Dites d’où vient la personne pour suivre la route après le repère.',
  routing_unavailable: 'Itinéraire indisponible : zone en cercle autour du repère.',
  no_place_at_that_time: 'Aucun lieu à ce temps de trajet.',
}

function travel(profile: string | null | undefined): string {
  return profile === 'car' ? 'en voiture' : 'à pied'
}

// The zone as drawn: a circle, the stretch of road a direction names, or the
// band a travel time names. Returns the bounds to show and the count wording.
function drawZone(r: ZoneResult, center: L.LatLng): { bounds: L.LatLngBounds; where: string } {
  const color = css('--brand')
  if (r.shape && r.kind === 'stretch') {
    const line = L.geoJSON(r.shape as GeoJSON.GeoJsonObject, {
      interactive: false,
      style: { color, weight: 8, opacity: 0.4, lineCap: 'round' },
    }).addTo(shapes)
    L.circleMarker(center, { radius: 6, color: css('--foreground'), weight: 2, fillOpacity: 0.9, interactive: false }).addTo(marks)
    return { bounds: line.getBounds().extend(center), where: `le long de ${r.length_m} m de route` }
  }
  if (r.shape && r.kind === 'ring') {
    const ring = L.geoJSON(r.shape as GeoJSON.GeoJsonObject, {
      interactive: false,
      style: { color, weight: 1, fillColor: color, fillOpacity: 0.14 },
    }).addTo(shapes)
    L.circleMarker(center, { radius: 6, color: css('--foreground'), weight: 2, fillOpacity: 0.9, interactive: false }).addTo(marks)
    return { bounds: ring.getBounds().extend(center), where: `à environ ${r.minutes} min ${travel(r.profile)}` }
  }
  const circle = L.circle(center, { radius: r.radius_m, color, weight: 1.5, fillOpacity: 0.06, interactive: false }).addTo(shapes)
  return { bounds: circle.getBounds(), where: `à moins de ${r.radius_m} m` }
}

function viewZone(r: ZoneResult) {
  reset()
  const center = L.latLng(r.lat, r.lng)
  const { bounds, where } = drawZone(r, center)
  show(bounds, 19)
  const count = r.truncated
    ? `${r.buildings_in_zone} bâtiments ${where}, les ${r.codes.length} plus proches listés.`
    : `${r.buildings_in_zone} bâtiments ${where}.`
  pickingPanel('Votre bâtiment', [place(r.admin), count].filter(Boolean).join(' · '), {
    codes: r.codes,
    pickUrl: r.pick_url,
    center,
  })
  const hint = r.hint ? ZONE_HINTS[r.hint] : undefined
  if (hint) panel.insertBefore(h('p', { class: 'note-inline' }, hint), panel.children[2] ?? null)
  void outlineFor(r.admin.fokontany?.pcode)
}

// ── Routes (route, plan_trip, suggest_meeting_point) ─────────────────────────

function letterIcon(letter: string): L.DivIcon {
  return L.divIcon({ className: 'num num-end', html: `<span>${letter}</span>`, iconSize: [26, 26], iconAnchor: [13, 13] })
}

function drawLine(line: GeoJSON.LineString | null | undefined): L.LatLngBounds | null {
  if (!line) return null
  return L.geoJSON(line, {
    interactive: false,
    style: { color: css('--brand'), weight: 5, opacity: 0.85, lineCap: 'round', lineJoin: 'round' },
  })
    .addTo(shapes)
    .getBounds()
}

function notesNode(notes: Notes): HTMLElement {
  return h('p', { class: 'fine' }, notes.fr.join(' '))
}

function placeName(p: Place): Child {
  return p.code ? codeNode(p.code) : p.label
}

function rowsOf<T>(label: string, items: T[], content: (item: T, i: number) => Child[], at: (item: T) => L.LatLng, onSelect?: (item: T, i: number) => void): HTMLElement {
  const list = h('ol', { class: 'rows', 'aria-label': label })
  items.forEach((item, i) => {
    const row = h('button', { type: 'button', class: 'row', 'aria-pressed': 'false' }, ...content(item, i))
    row.addEventListener('click', () => {
      for (const b of list.querySelectorAll('button')) b.setAttribute('aria-pressed', String(b === row))
      show(at(item), 17)
      onSelect?.(item, i)
    })
    list.append(h('li', {}, row))
  })
  return list
}

function viewRoute(r: RouteResult) {
  reset()
  const a = L.latLng(r.origin.lat, r.origin.lng)
  const b = L.latLng(r.destination.lat, r.destination.lng)
  L.marker(a, { icon: letterIcon('A'), title: r.origin.label, keyboard: false }).addTo(marks)
  L.marker(b, { icon: letterIcon('B'), title: r.destination.label, keyboard: false }).addTo(marks)
  show((drawLine(r.line) ?? L.latLngBounds(a, b)).extend(a).extend(b), 17)
  const steps = rowsOf('Étapes', r.steps, (s, i) => [
    h('span', { class: 'num-chip', 'aria-hidden': 'true' }, String(i + 1)),
    h('span', { class: 'row-text' }, h('span', {}, s.instruction_fr)),
  ], (s) => L.latLng(s.lat, s.lng))
  fill(panel,
    h('h1', {}, 'Itinéraire'),
    h('p', { class: 'muted' }, r.summary_fr),
    steps,
    notesNode(r.notes),
    r.destination.url ? h('div', { class: 'actions' }, linkButton('Voir l’arrivée sur adiresy.mg', r.destination.url)) : null,
  )
}

function minutesText(seconds: number): string {
  const m = Math.max(1, Math.ceil(seconds / 60))
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, '0')}`
}

function viewTrip(r: TripResult) {
  reset()
  const start = L.latLng(r.start.lat, r.start.lng)
  L.marker(start, { icon: letterIcon('D'), title: 'Départ', keyboard: false }).addTo(marks)
  const visits = r.stops.filter((s) => s.stop !== null)
  visits.forEach((s, i) => {
    L.marker([s.place.lat, s.place.lng], { icon: candidateIcon(i + 1), title: s.place.label, keyboard: false }).addTo(marks)
  })
  const bounds = drawLine(r.line) ?? L.latLngBounds([start])
  for (const s of visits) bounds.extend([s.place.lat, s.place.lng])
  show(bounds.extend(start), 16)
  const rows = rowsOf('Arrêts dans l’ordre', visits, (s, i) => [
    h('span', { class: 'num-chip', 'aria-hidden': 'true' }, String(i + 1)),
    h('span', { class: 'row-text' }, h('span', { class: 'name' }, placeName(s.place)), s.commune ? h('span', { class: 'muted' }, s.commune.name) : null),
    h('span', { class: 'muted tabular' }, minutesText(s.arrive_after_s)),
  ], (s) => L.latLng(s.place.lat, s.place.lng))
  fill(panel,
    h('h1', {}, 'Tournée'),
    h('p', { class: 'muted' }, r.summary_fr),
    rows,
    r.unreachable_stops.length ? h('p', { class: 'note-inline' }, `Hors du réseau routier : arrêts ${r.unreachable_stops.map((n) => n + 1).join(', ')}.`) : null,
    notesNode(r.notes),
  )
}

function viewMeeting(r: MeetingResult) {
  reset()
  const a = L.latLng(r.a.lat, r.a.lng)
  const b = L.latLng(r.b.lat, r.b.lng)
  L.marker(a, { icon: letterIcon('A'), title: r.a.label, keyboard: false }).addTo(marks)
  L.marker(b, { icon: letterIcon('B'), title: r.b.label, keyboard: false }).addTo(marks)
  const bounds = L.latLngBounds(a, b)
  r.candidates.forEach((c, i) => {
    L.marker([c.lat, c.lng], { icon: candidateIcon(i + 1), title: c.name, keyboard: false }).addTo(marks)
    bounds.extend([c.lat, c.lng])
  })
  show(bounds, 16)
  if (!r.candidates.length) {
    fill(panel, h('h1', {}, 'Rendez-vous'), h('p', {}, 'Aucun lieu public connu entre les deux.'), notesNode(r.notes))
    return
  }
  const box = h('div', { id: 'selected' })
  const rows = rowsOf('Lieux de rendez-vous', r.candidates, (c, i) => [
    h('span', { class: 'num-chip', 'aria-hidden': 'true' }, String(i + 1)),
    h('span', { class: 'row-text' },
      h('span', { class: 'name' }, c.name),
      h('span', { class: 'muted' }, [c.class_label, c.fokontany && `Fokontany ${c.fokontany.name}`].filter(Boolean).join(' · ')),
      h('span', { class: 'muted tabular' }, `A : ${c.minutes_from_a} min · B : ${c.minutes_from_b} min`),
    ),
  ], (c) => L.latLng(c.lat, c.lng), (c) => {
    const propose = h('button', { type: 'button', class: 'btn btn-primary' }, 'Proposer ce lieu')
    propose.addEventListener('click', () => {
      const where = c.fokontany ? ` (Fokontany ${c.fokontany.name})` : ''
      const code = c.code ? `, code ${c.code.code} (${c.code.url})` : ''
      void app
        .sendMessage({ role: 'user', content: [{ type: 'text', text: `Rendez-vous : ${c.name}${where}${code}.` }] })
        .then(() => markChosen(propose))
        .catch(() => say(`Dites dans la conversation : rendez-vous à ${c.name}.`))
    })
    fill(box, h('div', { class: 'actions' }, propose, c.code ? linkButton('Voir sur adiresy.mg', c.code.url) : null))
  })
  fill(panel, h('h1', {}, 'Rendez-vous'), h('p', { class: 'muted' }, 'Le temps le plus long des deux compte.'), rows, box, notesNode(r.notes))
}

function candidateIcon(n: number): L.DivIcon {
  return L.divIcon({ className: 'num', html: `<span>${n}</span>`, iconSize: [26, 26], iconAnchor: [13, 13] })
}

function viewLandmarks(r: LandmarkResult) {
  reset()
  if (!r.candidates.length) {
    fill(panel, 
      h('h1', {}, 'Repères'),
      h('p', {}, r.hint === 'not_in_area' ? 'Aucun repère de ce nom dans cette zone.' : 'Aucun repère trouvé pour ces mots.'),
    )
    return
  }
  const markers: L.Marker[] = []
  const rows = h('ol', { class: 'rows', 'aria-label': 'Repères possibles' })
  const box = h('div', { id: 'selected' })
  r.candidates.forEach((c: Candidate, i) => {
    const m = L.marker([c.lat, c.lng], { icon: candidateIcon(i + 1), title: c.name, keyboard: false }).addTo(marks)
    markers.push(m)
    const row = h(
      'button',
      { type: 'button', class: 'row', 'aria-pressed': 'false' },
      h('span', { class: 'num-chip', 'aria-hidden': 'true' }, String(i + 1)),
      h('span', { class: 'row-text' }, h('span', { class: 'name' }, c.name), h('span', { class: 'muted' }, [c.class_label, place(c.admin)].filter(Boolean).join(' · '))),
    )
    const select = () => {
      for (const b of rows.querySelectorAll('button')) b.setAttribute('aria-pressed', String(b === row))
      show(L.latLng(c.lat, c.lng), 18)
      const pick = h('button', { type: 'button', class: 'btn btn-primary' }, 'Choisir ce repère')
      pick.addEventListener('click', () => {
        const where = place(c.admin)
        void app
          .sendMessage({ role: 'user', content: [{ type: 'text', text: `Le repère est le n° ${i + 1} : ${c.name}${where ? `, ${where}` : ''}.` }] })
          .then(() => markChosen(pick))
          .catch(() => say(`Dites dans la conversation : repère n° ${i + 1}.`))
      })
      fill(box, h('div', { class: 'actions' }, pick, linkButton('Ouvrir sur adiresy.mg', c.pick_url)))
    }
    row.addEventListener('click', select)
    m.on('click', select)
    rows.append(h('li', {}, row))
  })
  show(L.featureGroup(markers).getBounds(), 16)
  fill(panel, 
    h('h1', {}, 'Repères'),
    r.ambiguous && r.question ? h('p', {}, r.question.text_fr) : h('p', { class: 'muted' }, 'Choisissez le bon repère.'),
    rows,
    box,
  )
}

function viewError(title: string, text: string) {
  reset()
  // The SDK prefixes tool errors in English; the API's message is the useful part.
  fill(panel, h('h1', {}, title), h('p', {}, text.replace(/^Error executing tool \w+: /, '')))
}

// ── Wiring ───────────────────────────────────────────────────────────────────

let input: Record<string, unknown> = {}

function toolName(): string {
  return app.getHostContext()?.toolInfo?.tool.name ?? ''
}

function render(data: Record<string, unknown>) {
  const name = toolName()
  if (name === 'route' || 'steps' in data) return viewRoute(data as unknown as RouteResult)
  if (name === 'plan_trip' || 'order' in data) return viewTrip(data as unknown as TripResult)
  if (name === 'suggest_meeting_point' || 'distance_apart_m' in data) return viewMeeting(data as unknown as MeetingResult)
  if (name === 'find_landmark' || 'candidates' in data) return viewLandmarks(data as unknown as LandmarkResult)
  if (name === 'zone_around' || 'radius_m' in data) return viewZone(data as unknown as ZoneResult)
  if (name === 'locate_point' || 'in_madagascar' in data) {
    const lat = Number(input.lat)
    const lng = Number(input.lng)
    return viewPoint(data as unknown as PointResult, Number.isFinite(lat) && Number.isFinite(lng) ? L.latLng(lat, lng) : null)
  }
  if ('code' in data) return viewCode(data as unknown as CodeResult)
  viewError('Carte indisponible', 'Cette réponse ne se dessine pas sur la carte.')
}

function applyContext(ctx: McpUiHostContext | undefined) {
  if (!ctx) return
  if (ctx.theme) setTheme(ctx.theme === 'dark' ? 'dark' : 'light')
  if (ctx.styles?.variables) applyHostStyleVariables(ctx.styles.variables)
  if (ctx.styles?.css?.fonts) applyHostFonts(ctx.styles.css.fonts)
}

app.ontoolinput = (params) => {
  input = (params.arguments ?? {}) as Record<string, unknown>
}
app.ontoolresult = (params) => {
  if (params.isError) {
    const first = params.content?.find((c) => c.type === 'text')
    viewError('Aucun résultat', first && 'text' in first ? String(first.text) : 'La recherche a échoué.')
    return
  }
  const data = params.structuredContent as Record<string, unknown> | undefined
  if (data) render(data)
  else viewError('Carte indisponible', 'Cette réponse ne se dessine pas sur la carte.')
}
app.ontoolcancelled = () => viewError('Recherche annulée', 'La recherche a été annulée.')
app.onhostcontextchanged = (ctx) => applyContext(ctx)

setTheme(window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')
app
  .connect()
  .then(() => applyContext(app.getHostContext()))
  .catch(() => viewError('Carte indisponible', 'Cette page s’affiche dans une conversation compatible avec MCP Apps.'))
