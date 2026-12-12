// The tools' structuredContent, as the MCP server's output models define it.

export interface Unit {
  name: string
  pcode: string
}

export interface Admin {
  region?: Unit | null
  district?: Unit | null
  commune?: Unit | null
  fokontany?: Unit | null
  boundary_version?: string | null
}

export interface Code {
  code: string
  url: string
  distance_m?: number | null
  is_verified?: boolean
  lat?: number | null
  lng?: number | null
}

export interface CodeResult {
  code: string
  url: string
  is_verified: boolean
  lat: number | null
  lng: number | null
  admin: Admin
  sentence_fr?: string | null
}

export interface PointResult {
  in_madagascar: boolean
  admin: Admin
  codes: Code[]
  landmark_sentence?: string | null
}

export interface Candidate {
  name: string
  class_label?: string | null
  lat: number
  lng: number
  admin: Admin
  codes: Code[]
  pick_url: string
}

export interface LandmarkResult {
  ambiguous: boolean
  candidates: Candidate[]
  question?: { text_fr: string } | null
  hint?: string | null
}

export interface ZoneResult {
  kind?: 'circle' | 'stretch' | 'ring'
  lat: number
  lng: number
  radius_m: number
  minutes?: number | null
  profile?: string | null
  length_m?: number | null
  shape?: GeoJSON.Geometry | null
  hint?: string | null
  admin: Admin
  buildings_in_zone: number
  codes: Code[]
  truncated: boolean
  pick_url: string
}

export interface Picked {
  code?: string | null
  url?: string | null
  lat?: number | null
  lng?: number | null
  inside?: boolean
  is_verified?: boolean
  fokontany?: string | null
  footprint?: GeoJSON.Polygon | null
}

export interface Shapes {
  footprint?: GeoJSON.Polygon | null
  outline?: GeoJSON.Geometry | null
  admin?: Admin | null
}

export interface Place {
  kind: string
  label: string
  lat: number
  lng: number
  code?: string | null
  url?: string | null
}

export interface Notes {
  fr: string[]
  mg: string[]
}

export interface Step {
  instruction_fr: string
  distance_m: number
  lat: number
  lng: number
}

export interface RouteResult {
  origin: Place
  destination: Place
  summary_fr: string
  line: GeoJSON.LineString
  steps: Step[]
  notes: Notes
}

export interface TripStop {
  stop: number | null
  place: Place
  arrive_after_s: number
  commune?: Unit | null
}

export interface TripResult {
  start: Place
  order: number[]
  stops: TripStop[]
  summary_fr: string
  line?: GeoJSON.LineString | null
  unreachable_stops: number[]
  notes: Notes
}

export interface MeetingCandidate {
  name: string
  class_label?: string | null
  lat: number
  lng: number
  minutes_from_a: number
  minutes_from_b: number
  fokontany?: Unit | null
  code?: Code | null
}

export interface MeetingResult {
  a: Place
  b: Place
  candidates: MeetingCandidate[]
  hint?: string | null
  notes: Notes
}
