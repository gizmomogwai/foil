from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import logging
from math import asin, cos, isclose, radians, sin, sqrt
import os
from pathlib import Path
from typing import Callable
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .gpx import Recording, TrackCenter, average_location_center, load_recording

LOGGER = logging.getLogger("foil_server.geocoding")

CACHE_VERSION = 1
FAILURE_RETRY_AFTER = timedelta(hours=6)
EARTH_RADIUS_M = 6_371_000.0
OVERPASS_RADIUS_M = 200
DEFAULT_TIMEOUT_S = 10.0
DEFAULT_OVERPASS_URL = "https://overpass-api.de/api/interpreter"
DEFAULT_NOMINATIM_URL = "https://nominatim.openstreetmap.org/reverse"
DEFAULT_USER_AGENT = "FoilServer/1.0 (+https://github.com/gizmomogwai/foil)"

HttpFetcher = Callable[[Request, float], bytes]


@dataclass(slots=True, frozen=True)
class ResolvedTrackLocation:
    label: str
    provider: str
    kind: str
    center: TrackCenter

    def to_json(self) -> dict[str, object]:
        return {
            "label": self.label,
            "provider": self.provider,
            "kind": self.kind,
            "center": self.center.to_json(),
        }


class LocationLookupService:
    def __init__(
        self,
        *,
        overpass_url: str | None = None,
        nominatim_url: str | None = None,
        user_agent: str | None = None,
        fetcher: HttpFetcher | None = None,
        enabled: bool | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
    ):
        self.overpass_url = overpass_url or os.environ.get(
            "FOIL_OVERPASS_URL", DEFAULT_OVERPASS_URL
        )
        self.nominatim_url = nominatim_url or os.environ.get(
            "FOIL_NOMINATIM_URL", DEFAULT_NOMINATIM_URL
        )
        self.user_agent = user_agent or os.environ.get(
            "FOIL_GEOCODING_USER_AGENT", DEFAULT_USER_AGENT
        )
        self.fetcher = fetcher or _default_fetch
        self.enabled = location_lookup_enabled() if enabled is None else enabled
        self.timeout_s = timeout_s

    def resolve(self, center: TrackCenter) -> ResolvedTrackLocation | None:
        if not self.enabled:
            return None

        location = self._lookup_nearest_lake(center)
        if location is not None:
            return location

        return self._reverse_geocode(center)

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "User-Agent": self.user_agent,
        }
        if extra is not None:
            headers.update(extra)
        return headers

    def _fetch_json(self, request: Request) -> object:
        LOGGER.info(
            "Location lookup request: %s %s", request.get_method(), request.full_url
        )
        if request.data:
            LOGGER.info("Location lookup replay: %s", _request_log_url(request))
        payload = self.fetcher(request, self.timeout_s)
        return json.loads(payload.decode("utf-8"))

    def _lookup_nearest_lake(self, center: TrackCenter) -> ResolvedTrackLocation | None:
        query = f"""
[out:json][timeout:25];
(
  nwr(around:{OVERPASS_RADIUS_M},{center.lat:.8f},{center.lon:.8f})["name"]["natural"="water"];
);
out center tags;
""".strip()

        request = Request(
            self.overpass_url,
            data=query.encode("utf-8"),
            headers=self._headers({"Content-Type": "text/plain; charset=utf-8"}),
            method="POST",
        )
        payload = self._fetch_json(request)
        if not isinstance(payload, dict):
            raise ValueError("invalid Overpass response payload")

        elements = payload.get("elements")
        if not isinstance(elements, list):
            raise ValueError("invalid Overpass response elements")

        candidates: list[tuple[int, float, str, str]] = []
        for element in elements:
            if not isinstance(element, dict):
                continue

            tags = element.get("tags")
            if not isinstance(tags, dict):
                continue

            name = _clean_label(tags.get("name"))
            if name is None:
                continue

            feature_kind = _classify_overpass_feature(tags)
            if feature_kind is None:
                continue

            coordinates = _extract_overpass_coordinates(element)
            if coordinates is None:
                continue

            feature_lat, feature_lon = coordinates
            distance_m = _haversine_distance_m(
                center.lat, center.lon, feature_lat, feature_lon
            )
            rank = _feature_rank(feature_kind)
            candidates.append((rank, distance_m, name, feature_kind))

        if not candidates:
            return None

        _, _, name, kind = min(candidates)
        return ResolvedTrackLocation(
            label=name, provider="overpass", kind=kind, center=center
        )

    def _reverse_geocode(self, center: TrackCenter) -> ResolvedTrackLocation | None:
        params = urlencode(
            {
                "format": "jsonv2",
                "lat": f"{center.lat:.8f}",
                "lon": f"{center.lon:.8f}",
                "zoom": "10",
                "addressdetails": "1",
            }
        )
        request = Request(
            f"{self.nominatim_url}?{params}",
            headers=self._headers(),
            method="GET",
        )
        payload = self._fetch_json(request)
        if not isinstance(payload, dict):
            raise ValueError("invalid Nominatim response payload")

        label = _format_nominatim_label(payload)
        if label is None:
            return None

        return ResolvedTrackLocation(
            label=label, provider="nominatim", kind="locality", center=center
        )


def location_lookup_enabled() -> bool:
    value = os.environ.get("FOIL_LOCATION_LOOKUP_ENABLED", "1").strip().lower()
    return value not in {"0", "false", "no", "off"}


def default_location_cache_path(source_path: Path) -> Path:
    source_path = Path(source_path)
    name = source_path.name
    if name.endswith(".gpx.gz"):
        stem = name[:-7]
    elif name.endswith(".gpx"):
        stem = name[:-4]
    else:
        stem = source_path.stem
    return source_path.with_name(f"{stem}.location.json")


def location_cache_requires_refresh(
    source_path: Path,
    html_path: Path,
    *,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> bool:
    if not location_lookup_enabled():
        return False

    try:
        recording = load_recording(source_path)
    except (OSError, ValueError):
        return True

    center = average_location_center(recording.locations)
    if center is None:
        return False

    cache_path = default_location_cache_path(source_path)
    cache_entry = _load_cache_entry(cache_path)
    if cache_entry is None or not _cache_matches_center(cache_entry, center):
        return True

    status = cache_entry.get("status")
    if status == "resolved":
        if _location_from_cache(cache_entry) is None:
            return True
    elif status == "failed":
        if _failure_cache_expired(cache_entry, now()):
            return True
    else:
        return True

    try:
        return cache_path.stat().st_mtime > html_path.stat().st_mtime
    except OSError:
        return True


def resolve_recording_location(
    source_path: Path,
    recording: Recording,
    *,
    service: LocationLookupService | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> ResolvedTrackLocation | None:
    service = service or LocationLookupService()
    if not service.enabled:
        return None

    center = average_location_center(recording.locations)
    if center is None:
        return None

    cache_path = default_location_cache_path(source_path)
    cache_entry = _load_cache_entry(cache_path)
    current_time = now()

    if cache_entry is not None and _cache_matches_center(cache_entry, center):
        if cache_entry.get("status") == "resolved":
            cached_location = _location_from_cache(cache_entry)
            if cached_location is not None:
                return cached_location
        elif cache_entry.get("status") == "failed" and not _failure_cache_expired(
            cache_entry, current_time
        ):
            return None

    try:
        resolved_location = service.resolve(center)
    except (OSError, ValueError) as exc:
        LOGGER.warning("Location lookup failed for %s: %s", Path(source_path).name, exc)
        _write_cache_entry(
            cache_path,
            {
                "version": CACHE_VERSION,
                "status": "failed",
                "checked_at": current_time.isoformat(),
                "center": center.to_json(),
                "error": str(exc),
            },
        )
        return None

    if resolved_location is None:
        _write_cache_entry(
            cache_path,
            {
                "version": CACHE_VERSION,
                "status": "failed",
                "checked_at": current_time.isoformat(),
                "center": center.to_json(),
                "error": "No nearby lake or locality found",
            },
        )
        return None

    _write_cache_entry(
        cache_path,
        {
            "version": CACHE_VERSION,
            "status": "resolved",
            "checked_at": current_time.isoformat(),
            **resolved_location.to_json(),
        },
    )
    return resolved_location


def _default_fetch(request: Request, timeout_s: float) -> bytes:
    with urlopen(request, timeout=timeout_s) as response:
        return response.read()


def _request_log_url(request: Request) -> str:
    data = request.data
    if not data:
        return request.full_url

    query_text = data.decode("utf-8")
    return f"https://overpass-turbo.eu/?{urlencode({'Q': query_text})}&R"


def _load_cache_entry(cache_path: Path) -> dict[str, object] | None:
    if not cache_path.exists():
        return None

    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        LOGGER.warning("Ignoring invalid location cache %s: %s", cache_path, exc)
        return None

    if not isinstance(payload, dict):
        LOGGER.warning("Ignoring unexpected location cache payload in %s", cache_path)
        return None

    if payload.get("version") != CACHE_VERSION:
        return None

    return payload


def _write_cache_entry(cache_path: Path, payload: dict[str, object]) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = cache_path.with_name(f"{cache_path.name}.tmp")
    try:
        temp_path.write_text(
            json.dumps(payload, separators=(",", ":")), encoding="utf-8"
        )
        temp_path.replace(cache_path)
    except OSError as exc:
        LOGGER.warning("Could not write location cache %s: %s", cache_path, exc)
        try:
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            LOGGER.warning("Could not clean up temporary location cache %s", temp_path)


def _cache_matches_center(cache_entry: dict[str, object], center: TrackCenter) -> bool:
    payload = cache_entry.get("center")
    if not isinstance(payload, dict):
        return False

    lat = payload.get("lat")
    lon = payload.get("lon")
    if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
        return False

    return isclose(float(lat), center.lat, rel_tol=0.0, abs_tol=1e-9) and isclose(
        float(lon), center.lon, rel_tol=0.0, abs_tol=1e-9
    )


def _failure_cache_expired(
    cache_entry: dict[str, object], current_time: datetime
) -> bool:
    checked_at = cache_entry.get("checked_at")
    if not isinstance(checked_at, str):
        return True

    try:
        checked_at_dt = datetime.fromisoformat(checked_at)
    except ValueError:
        return True

    if checked_at_dt.tzinfo is None:
        checked_at_dt = checked_at_dt.replace(tzinfo=timezone.utc)

    return current_time - checked_at_dt >= FAILURE_RETRY_AFTER


def _location_from_cache(
    cache_entry: dict[str, object],
) -> ResolvedTrackLocation | None:
    label = _clean_label(cache_entry.get("label"))
    provider = _clean_label(cache_entry.get("provider"))
    kind = _clean_label(cache_entry.get("kind"))
    center_payload = cache_entry.get("center")
    if (
        label is None
        or provider is None
        or kind is None
        or not isinstance(center_payload, dict)
    ):
        return None

    lat = center_payload.get("lat")
    lon = center_payload.get("lon")
    if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
        return None

    return ResolvedTrackLocation(
        label=label,
        provider=provider,
        kind=kind,
        center=TrackCenter(lat=float(lat), lon=float(lon)),
    )


def _extract_overpass_coordinates(
    element: dict[str, object],
) -> tuple[float, float] | None:
    lat = element.get("lat")
    lon = element.get("lon")
    if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
        return (float(lat), float(lon))

    center = element.get("center")
    if not isinstance(center, dict):
        return None

    lat = center.get("lat")
    lon = center.get("lon")
    if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
        return (float(lat), float(lon))

    return None


def _classify_overpass_feature(tags: dict[str, object]) -> str | None:
    water = _clean_label(tags.get("water"))
    natural = _clean_label(tags.get("natural"))

    if water in {"lake", "reservoir", "pond", "lagoon"}:
        return water
    if water is not None:
        return None
    if natural == "water":
        return "water"
    return None


def _feature_rank(kind: str) -> int:
    if kind == "lake":
        return 0
    if kind == "reservoir":
        return 1
    if kind == "pond":
        return 2
    if kind == "lagoon":
        return 3
    return 4


def _format_nominatim_label(payload: dict[str, object]) -> str | None:
    name = _clean_label(payload.get("name"))
    display_name = _clean_label(payload.get("display_name"))
    address = payload.get("address")
    if not isinstance(address, dict):
        return name or _short_display_name(display_name)

    primary = _first_label(
        [
            address.get("lake"),
            address.get("reservoir"),
            address.get("water"),
            name,
            address.get("hamlet"),
            address.get("village"),
            address.get("town"),
            address.get("municipality"),
            address.get("city"),
            address.get("county"),
            address.get("state"),
        ]
    )
    secondary = _first_label(
        [
            address.get("municipality"),
            address.get("county"),
            address.get("state"),
            address.get("country"),
        ],
        exclude={primary} if primary is not None else set(),
    )
    if primary is not None and secondary is not None:
        return f"{primary}, {secondary}"
    if primary is not None:
        return primary
    return _short_display_name(display_name)


def _first_label(values: list[object], exclude: set[str] | None = None) -> str | None:
    excluded = exclude or set()
    for value in values:
        cleaned = _clean_label(value)
        if cleaned is not None and cleaned not in excluded:
            return cleaned
    return None


def _short_display_name(value: str | None) -> str | None:
    if value is None:
        return None
    parts = [part.strip() for part in value.split(",") if part.strip()]
    if not parts:
        return None
    return ", ".join(parts[:2])


def _clean_label(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def _haversine_distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    lat1_rad = radians(lat1)
    lat2_rad = radians(lat2)
    delta_lat = radians(lat2 - lat1)
    delta_lon = radians(lon2 - lon1)
    haversine = (
        sin(delta_lat / 2.0) ** 2
        + cos(lat1_rad) * cos(lat2_rad) * sin(delta_lon / 2.0) ** 2
    )
    return 2.0 * EARTH_RADIUS_M * asin(min(1.0, sqrt(haversine)))
