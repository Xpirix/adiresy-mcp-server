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
  lat: number
  lng: number
  radius_m: number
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
