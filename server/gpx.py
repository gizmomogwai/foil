from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import gzip
from io import BytesIO
from pathlib import Path
from typing import Iterable
import xml.etree.ElementTree as ET

NS = {
    "gpx": "http://www.topografix.com/GPX/1/1",
    "gpxtpx": "http://www.garmin.com/xmlschemas/TrackPointExtension/v1",
    "foil": "urn:foil:gpx:1",
}


@dataclass(slots=True, frozen=True)
class Location:
    time: datetime
    lat: float
    lon: float
    ele: float | None
    speed_kmh: float
    hacc: float

    def to_json(self) -> dict[str, float | None]:
        return {
            "time_ms": _to_ms(self.time),
            "lat": self.lat,
            "lon": self.lon,
            "ele": self.ele,
            "speed_kmh": self.speed_kmh,
            "hacc": self.hacc,
        }


@dataclass(slots=True, frozen=True)
class HeartRate:
    time: datetime
    bpm: float

    def to_json(self) -> dict[str, float]:
        return {"time_ms": _to_ms(self.time), "bpm": self.bpm}


@dataclass(slots=True, frozen=True)
class Acceleration:
    time: datetime
    x: float
    y: float
    z: float
    mag: float

    def to_json(self) -> dict[str, float]:
        return {
            "time_ms": _to_ms(self.time),
            "x": self.x,
            "y": self.y,
            "z": self.z,
            "mag": self.mag,
        }


@dataclass(slots=True, frozen=True)
class Recording:
    locations: list[Location]
    heart_rates: list[HeartRate]
    accelerations: list[Acceleration]
    rms_times_ms: list[float]
    rms_values: list[float]

    def to_json(self) -> dict[str, object]:
        return {
            "locations": [location.to_json() for location in self.locations],
            "heart_rates": [heart_rate.to_json() for heart_rate in self.heart_rates],
            "accelerations": [
                acceleration.to_json() for acceleration in self.accelerations
            ],
            "rms_times_ms": self.rms_times_ms,
            "rms_values": self.rms_values,
        }


@dataclass(slots=True, frozen=True)
class TrackCenter:
    lat: float
    lon: float

    def to_json(self) -> dict[str, float]:
        return {"lat": self.lat, "lon": self.lon}


def load_recording(path: Path) -> Recording:
    path = Path(path)
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as handle:
        return parse_xml_bytes(handle.read())


def parse_gpx_gz_bytes(data: bytes) -> Recording:
    with gzip.GzipFile(fileobj=BytesIO(data)) as handle:
        return parse_xml_bytes(handle.read())


def parse_xml_bytes(xml_bytes: bytes) -> Recording:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise ValueError(f"invalid GPX XML: {exc}") from exc

    locations: list[Location] = []
    heart_rates: list[HeartRate] = []
    accelerations: list[Acceleration] = []

    for trkpt in root.findall(".//gpx:trkseg/gpx:trkpt", NS):
        track_time = _parse_iso(
            _required_text(trkpt.findtext("gpx:time", namespaces=NS), "trkpt time")
        )
        lat = _required_float(trkpt.get("lat"), "trkpt lat")
        lon = _required_float(trkpt.get("lon"), "trkpt lon")

        ele_text = trkpt.findtext("gpx:ele", default=None, namespaces=NS)
        ele = float(ele_text) if ele_text is not None else None

        samples_el = trkpt.find(".//foil:samples", NS)
        speed_ms = (
            _float_or_default(samples_el.get("speedMetersPerSecond"), 0.0)
            if samples_el is not None
            else 0.0
        )
        hacc = (
            _float_or_default(samples_el.get("horizontalAccuracyMeters"), -1.0)
            if samples_el is not None
            else -1.0
        )

        locations.append(
            Location(
                time=track_time,
                lat=lat,
                lon=lon,
                ele=ele,
                speed_kmh=speed_ms * 3.6,
                hacc=hacc,
            )
        )

        sample_heart_rates: list[HeartRate] = []
        if samples_el is not None:
            sample_heart_rates, sample_accelerations = _collect_samples(samples_el)
            heart_rates.extend(sample_heart_rates)
            accelerations.extend(sample_accelerations)

        if not sample_heart_rates:
            hr_text = trkpt.findtext(".//gpxtpx:hr", default=None, namespaces=NS)
            if hr_text is not None:
                heart_rates.append(HeartRate(time=track_time, bpm=float(hr_text)))

    meta_samples = root.find(".//gpx:metadata/gpx:extensions/foil:samples", NS)
    if meta_samples is not None:
        meta_heart_rates, meta_accelerations = _collect_samples(meta_samples)
        heart_rates.extend(meta_heart_rates)
        accelerations.extend(meta_accelerations)

    locations.sort(key=lambda item: item.time)
    heart_rates = _dedupe_heart_rates(sorted(heart_rates, key=lambda item: item.time))
    accelerations.sort(key=lambda item: item.time)

    rms_times_ms, rms_values = compute_rms(accelerations, 0.5)

    return Recording(
        locations=locations,
        heart_rates=heart_rates,
        accelerations=accelerations,
        rms_times_ms=rms_times_ms,
        rms_values=rms_values,
    )


def compute_rms(
    accelerations: list[Acceleration], window_secs: float = 0.5
) -> tuple[list[float], list[float]]:
    if len(accelerations) < 2:
        return ([], [])

    intervals = sorted(
        second.time.timestamp() - first.time.timestamp()
        for first, second in zip(accelerations, accelerations[1:])
        if second.time > first.time
    )
    dt = intervals[len(intervals) // 2] if intervals else 0.01
    fs = 1.0 / dt
    half_window = max(1, round(window_secs * fs / 2.0))

    mags_sq = [acceleration.mag * acceleration.mag for acceleration in accelerations]
    prefix = [0.0]
    for value in mags_sq:
        prefix.append(prefix[-1] + value)

    rms_values: list[float] = []
    for index in range(len(mags_sq)):
        lower = max(0, index - half_window)
        upper = min(len(mags_sq), index + half_window + 1)
        window_sum = prefix[upper] - prefix[lower]
        rms_values.append((window_sum / (upper - lower)) ** 0.5)

    return ([_to_ms(acceleration.time) for acceleration in accelerations], rms_values)


def average_location_center(locations: Iterable[Location]) -> TrackCenter | None:
    lat_sum = 0.0
    lon_sum = 0.0
    count = 0

    for location in locations:
        lat_sum += location.lat
        lon_sum += location.lon
        count += 1

    if count == 0:
        return None

    return TrackCenter(lat=lat_sum / count, lon=lon_sum / count)


def _collect_samples(
    samples_el: ET.Element,
) -> tuple[list[HeartRate], list[Acceleration]]:
    heart_rates: list[HeartRate] = []
    accelerations: list[Acceleration] = []

    for heart_rate_el in samples_el.findall("foil:heartRate", NS):
        time_value = heart_rate_el.get("time")
        bpm_value = heart_rate_el.get("bpm")
        if time_value is None or bpm_value is None:
            continue
        heart_rates.append(HeartRate(time=_parse_iso(time_value), bpm=float(bpm_value)))

    for acceleration_el in samples_el.findall("foil:acceleration", NS):
        time_value = acceleration_el.get("time")
        x_value = acceleration_el.get("x")
        y_value = acceleration_el.get("y")
        z_value = acceleration_el.get("z")
        if None in (time_value, x_value, y_value, z_value):
            continue
        x = float(x_value)
        y = float(y_value)
        z = float(z_value)
        accelerations.append(
            Acceleration(
                time=_parse_iso(time_value),
                x=x,
                y=y,
                z=z,
                mag=(x * x + y * y + z * z) ** 0.5,
            )
        )

    return heart_rates, accelerations


def to_pumpfoil_bytes(data: bytes) -> bytes:
    """Return a pumpfoil.org-compatible GPX (uncompressed, plain XML).

    Changes made vs. the native format:
    - Decompresses gzip input.
    - Injects <gpxtpx:hr> on each trkpt from <foil:heartRate> readings
      (nearest by timestamp) when the trkpt doesn't already have one.
    - Removes <foil:heartRate> elements (pumpfoil.org ignores them anyway).
    """
    if data[:2] == b"\x1f\x8b":
        with gzip.GzipFile(fileobj=BytesIO(data)) as fh:
            data = fh.read()

    ET.register_namespace("", "http://www.topografix.com/GPX/1/1")
    ET.register_namespace("gpxtpx", "http://www.garmin.com/xmlschemas/TrackPointExtension/v1")
    ET.register_namespace("foil", "urn:foil:gpx:1")

    root = ET.fromstring(data)
    _foil = "urn:foil:gpx:1"
    _tpx = "http://www.garmin.com/xmlschemas/TrackPointExtension/v1"
    _gpx = "http://www.topografix.com/GPX/1/1"

    parent_map = {child: parent for parent in root.iter() for child in parent}

    hr_readings: list[tuple[float, float]] = []
    hr_els_to_remove: list[tuple[ET.Element, ET.Element]] = []
    for el in root.iter(f"{{{_foil}}}heartRate"):
        t_str, bpm_str = el.get("time"), el.get("bpm")
        if t_str and bpm_str:
            hr_readings.append((_parse_iso(t_str).timestamp(), float(bpm_str)))
        parent = parent_map.get(el)
        if parent is not None:
            hr_els_to_remove.append((parent, el))
    hr_readings.sort(key=lambda r: r[0])

    for trkpt in root.iter(f"{{{_gpx}}}trkpt"):
        if trkpt.find(f".//{{{_tpx}}}hr") is not None:
            continue
        if not hr_readings:
            continue
        time_el = trkpt.find(f"{{{_gpx}}}time")
        if time_el is None or not time_el.text:
            continue
        t = _parse_iso(time_el.text.strip()).timestamp()
        nearest_bpm = min(hr_readings, key=lambda r: abs(r[0] - t))[1]

        ext = trkpt.find(f"{{{_gpx}}}extensions")
        if ext is None:
            ext = ET.SubElement(trkpt, f"{{{_gpx}}}extensions")
        tpe = ext.find(f"{{{_tpx}}}TrackPointExtension")
        if tpe is None:
            tpe = ET.SubElement(ext, f"{{{_tpx}}}TrackPointExtension")
        hr_el = ET.SubElement(tpe, f"{{{_tpx}}}hr")
        hr_el.text = str(round(nearest_bpm))

    for parent, el in hr_els_to_remove:
        parent.remove(el)

    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _dedupe_heart_rates(heart_rates: Iterable[HeartRate]) -> list[HeartRate]:
    deduped: list[HeartRate] = []
    seen: set[tuple[float, float]] = set()
    for heart_rate in heart_rates:
        key = (_to_ms(heart_rate.time), heart_rate.bpm)
        if key in seen:
            continue
        deduped.append(heart_rate)
        seen.add(key)
    return deduped


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _required_text(value: str | None, field_name: str) -> str:
    if value is None:
        raise ValueError(f"missing {field_name}")
    return value


def _required_float(value: str | None, field_name: str) -> float:
    if value is None:
        raise ValueError(f"missing {field_name}")
    return float(value)


def _float_or_default(value: str | None, default: float) -> float:
    return float(value) if value is not None else default


def _to_ms(value: datetime) -> float:
    return value.timestamp() * 1000.0
