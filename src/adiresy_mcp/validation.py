"""Input checks run before any API call, so a bad call spends no quota
(spec E, Limits). Plain functions: each returns the clean value or raises
`InvalidInput` with a sentence the model can act on."""

import re

from . import config

CODE_RE = re.compile(r"^\d{3}-[A-Z0-9]{3,5}-\d{5}$")
CODE_IN_URL_RE = re.compile(r"(\d{3}-[A-Za-z0-9]{3,5}-\d{5})")
PCODE_RE = re.compile(r"^MG\d{2,13}$")


class InvalidInput(ValueError):
    pass


def query(text: str) -> str:
    text = " ".join((text or "").split())
    if len(text) < config.QUERY_MIN_CHARS:
        raise InvalidInput(f"query needs at least {config.QUERY_MIN_CHARS} characters.")
    if len(text) > config.QUERY_MAX_CHARS:
        raise InvalidInput(
            f"query is limited to {config.QUERY_MAX_CHARS} characters: keep the place "
            "description only, not the whole message."
        )
    return text


def area(text: str | None) -> str | None:
    if text is None:
        return None
    text = " ".join(text.split())
    if not text:
        return None
    if len(text) > config.AREA_MAX_CHARS:
        raise InvalidInput(f"area is limited to {config.AREA_MAX_CHARS} characters.")
    return text


def is_pcode(text: str) -> bool:
    return bool(PCODE_RE.match(text.upper()))


def count(value: int | None, default: int, maximum: int, name: str) -> int:
    if value is None:
        return default
    if not 1 <= value <= maximum:
        raise InvalidInput(f"{name} must be between 1 and {maximum}.")
    return value


def radius(value: int | None) -> int:
    return count(value, config.DEFAULT_RADIUS_M, config.RADIUS_MAX_M, "radius_m")


def point(lat: float | None, lng: float | None) -> tuple[float, float]:
    if lat is None or lng is None:
        raise InvalidInput("lat and lng are both required.")
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise InvalidInput("lat must be within -90..90 and lng within -180..180.")
    return lat, lng


def optional_point(lat: float | None, lng: float | None) -> tuple[float, float] | None:
    if lat is None and lng is None:
        return None
    return point(lat, lng)


def code(text: str) -> str:
    """A code, or an adiresy.mg link that contains one."""
    raw = (text or "").strip()
    found = CODE_IN_URL_RE.search(raw)
    candidate = (found.group(1) if found else raw).upper()
    if not CODE_RE.match(candidate):
        # No example code here: next to a mistyped code, an example reads as
        # the answer (101-ARR6-5041 is not one digit away from a real code).
        raise InvalidInput(
            "This is not a whole Adiresy code: ask the person to read it again, never "
            "complete it. A code has a 3-digit District number, the Commune abbreviation "
            "and a 5-digit building serial, or comes as an adiresy.mg link."
        )
    return candidate


def optional_int(value: int | None, minimum: int, maximum: int, name: str) -> int | None:
    if value is None:
        return None
    if not minimum <= value <= maximum:
        raise InvalidInput(f"{name} must be between {minimum} and {maximum}.")
    return value


def pcode(text: str) -> str:
    clean = (text or "").strip().upper()
    if not PCODE_RE.match(clean):
        raise InvalidInput(
            "area must be a pcode like MG11101001 (from find_landmark, search or the "
            "adiresy://admin-hierarchy resource)."
        )
    return clean


def choice(value: str | None, allowed: tuple[str, ...], name: str) -> str | None:
    if value is None or value == "":
        return None
    if value not in allowed:
        raise InvalidInput(f"{name} must be one of: {', '.join(allowed)}.")
    return value


def text(value: str | None, maximum: int, name: str, *, required: bool = False) -> str | None:
    clean = " ".join((value or "").split())
    if not clean:
        if required:
            raise InvalidInput(f"{name} is required.")
        return None
    if len(clean) > maximum:
        raise InvalidInput(f"{name} is limited to {maximum} characters.")
    return clean


def place(value: str | None, name: str, *, required: bool = True) -> str | None:
    """A route end: a code (or an adiresy.mg link to one), a ref_id from
    find_landmark or search (osm:N123, landmark:…, listing:…), or lat,lng."""
    raw = (value or "").strip()
    if not raw:
        if required:
            raise InvalidInput(f"{name} is required: a code, a ref_id or lat,lng.")
        return None
    if len(raw) > config.PLACE_MAX_CHARS:
        raise InvalidInput(f"{name} is too long.")
    if CODE_IN_URL_RE.search(raw) or CODE_RE.match(raw.upper()):
        return code(raw)
    return raw


def places(values: list[str] | None, name: str, maximum: int) -> list[str]:
    if not values:
        raise InvalidInput(f"{name} needs at least one place.")
    if len(values) > maximum:
        raise InvalidInput(f"{name}: {maximum} places at most.")
    return [place(v, f"{name}[{i}]") for i, v in enumerate(values)]
