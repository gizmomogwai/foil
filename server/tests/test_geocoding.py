from __future__ import annotations

from datetime import datetime, timezone
import gzip
import json
from pathlib import Path
import tempfile
import unittest

from server.geocoding import (
    LocationLookupService,
    default_location_cache_path,
    location_cache_requires_refresh,
    resolve_recording_location,
)
from server.gpx import Location, Recording, TrackCenter

SAMPLE_GPX_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="Foil"
     xmlns="http://www.topografix.com/GPX/1/1">
  <trk>
    <trkseg>
      <trkpt lat="47.0000" lon="8.0000">
        <time>2026-05-11T10:00:05.000Z</time>
      </trkpt>
      <trkpt lat="47.0200" lon="8.0200">
        <time>2026-05-11T10:00:15.000Z</time>
      </trkpt>
    </trkseg>
  </trk>
</gpx>"""


def sample_recording(lat_offset: float = 0.0, lon_offset: float = 0.0) -> Recording:
    start = datetime(2026, 5, 11, 10, 0, 5, tzinfo=timezone.utc)
    return Recording(
        locations=[
            Location(
                time=start,
                lat=47.0 + lat_offset,
                lon=8.0 + lon_offset,
                ele=405.0,
                speed_kmh=12.0,
                hacc=5.0,
            ),
            Location(
                time=start,
                lat=47.1 + lat_offset,
                lon=8.1 + lon_offset,
                ele=406.0,
                speed_kmh=13.0,
                hacc=5.0,
            ),
        ],
        heart_rates=[],
        accelerations=[],
        rms_times_ms=[],
        rms_values=[],
    )


class LocationLookupServiceTests(unittest.TestCase):
    def test_lookup_prefers_overpass_named_lake(self):
        requests_seen = []

        def fetcher(request, _timeout):
            requests_seen.append((request.get_method(), request.full_url))
            return b'{"elements":[{"type":"relation","id":1,"center":{"lat":47.05,"lon":8.05},"tags":{"name":"Lake Zurich","water":"lake"}}]}'

        service = LocationLookupService(
            overpass_url="https://overpass.test/api/interpreter",
            nominatim_url="https://nominatim.test/reverse",
            fetcher=fetcher,
        )

        with self.assertLogs("foil_server.geocoding", level="INFO") as logs:
            location = service.resolve(TrackCenter(lat=47.05, lon=8.05))

        self.assertIsNotNone(location)
        self.assertEqual(location.label, "Lake Zurich")
        self.assertEqual(location.provider, "overpass")
        self.assertEqual(location.kind, "lake")
        self.assertEqual(
            requests_seen, [("POST", "https://overpass.test/api/interpreter")]
        )
        self.assertIn(
            "Location lookup request: POST https://overpass.test/api/interpreter",
            logs.output[0],
        )
        self.assertIn(
            "Location lookup replay helper (Overpass Turbo, not requested URL): https://overpass-turbo.eu/?Q=",
            logs.output[1],
        )
        self.assertIn("&R", logs.output[1])

    def test_lookup_falls_back_to_nominatim_when_no_lake_found(self):
        requests_seen = []

        def fetcher(request, _timeout):
            requests_seen.append((request.get_method(), request.full_url))
            if request.get_method() == "POST":
                return b'{"elements":[]}'
            return b'{"address":{"town":"Wollerau","state":"Schwyz"},"display_name":"Wollerau, Schwyz, Switzerland"}'

        service = LocationLookupService(
            overpass_url="https://overpass.test/api/interpreter",
            nominatim_url="https://nominatim.test/reverse",
            fetcher=fetcher,
        )

        with self.assertLogs("foil_server.geocoding", level="INFO") as logs:
            location = service.resolve(TrackCenter(lat=47.05, lon=8.05))

        self.assertIsNotNone(location)
        self.assertEqual(location.label, "Wollerau, Schwyz")
        self.assertEqual(location.provider, "nominatim")
        self.assertEqual(location.kind, "locality")
        self.assertEqual(len(requests_seen), 2)
        self.assertEqual(
            requests_seen[0], ("POST", "https://overpass.test/api/interpreter")
        )
        self.assertTrue(
            requests_seen[1][1].startswith("https://nominatim.test/reverse?")
        )
        self.assertIn(
            "Location lookup request: POST https://overpass.test/api/interpreter",
            logs.output[0],
        )
        self.assertIn(
            "Location lookup replay helper (Overpass Turbo, not requested URL): https://overpass-turbo.eu/?Q=",
            logs.output[1],
        )
        self.assertIn(
            "Location lookup request: GET https://nominatim.test/reverse?",
            logs.output[2],
        )


class RecordingLocationCacheTests(unittest.TestCase):
    def test_resolve_recording_location_caches_successful_lookup(self):
        requests_seen = []

        def fetcher(request, _timeout):
            requests_seen.append(request.full_url)
            return b'{"elements":[{"type":"relation","id":1,"center":{"lat":47.05,"lon":8.05},"tags":{"name":"Lake Zurich","water":"lake"}}]}'

        service = LocationLookupService(
            overpass_url="https://overpass.test/api/interpreter",
            nominatim_url="https://nominatim.test/reverse",
            fetcher=fetcher,
        )

        with tempfile.TemporaryDirectory() as tempdir:
            source_path = Path(tempdir) / "2026-05-11T10:00:05.gpx.gz"
            recording = sample_recording()

            first = resolve_recording_location(source_path, recording, service=service)
            second = resolve_recording_location(source_path, recording, service=service)

            self.assertEqual(first, second)
            self.assertEqual(len(requests_seen), 1)

    def test_resolve_recording_location_reuses_shared_cache_for_nearby_centers(self):
        requests_seen = []

        def fetcher(request, _timeout):
            requests_seen.append(request.full_url)
            return b'{"elements":[{"type":"relation","id":1,"center":{"lat":47.05,"lon":8.05},"tags":{"name":"Lake Zurich","water":"lake"}}]}'

        service = LocationLookupService(
            overpass_url="https://overpass.test/api/interpreter",
            nominatim_url="https://nominatim.test/reverse",
            fetcher=fetcher,
        )

        with tempfile.TemporaryDirectory() as tempdir:
            first_source_path = Path(tempdir) / "2026-05-11T10:00:05.gpx.gz"
            second_source_path = Path(tempdir) / "2026-05-12T10:00:05.gpx.gz"

            first = resolve_recording_location(
                first_source_path, sample_recording(), service=service
            )
            second = resolve_recording_location(
                second_source_path,
                sample_recording(lat_offset=0.01, lon_offset=0.01),
                service=service,
            )

            self.assertEqual(first, second)
            self.assertEqual(len(requests_seen), 1)
            self.assertEqual(
                default_location_cache_path(first_source_path),
                default_location_cache_path(second_source_path),
            )

    def test_resolve_recording_location_does_not_cache_lookup_failures(self):
        requests_seen = []

        def fetcher(request, _timeout):
            requests_seen.append(request.full_url)
            raise OSError("network unavailable")

        service = LocationLookupService(
            overpass_url="https://overpass.test/api/interpreter",
            nominatim_url="https://nominatim.test/reverse",
            fetcher=fetcher,
        )

        with tempfile.TemporaryDirectory() as tempdir:
            source_path = Path(tempdir) / "2026-05-11T10:00:05.gpx.gz"
            cache_path = default_location_cache_path(source_path)
            recording = sample_recording()

            first = resolve_recording_location(source_path, recording, service=service)
            second = resolve_recording_location(source_path, recording, service=service)

            self.assertIsNone(first)
            self.assertIsNone(second)
            self.assertEqual(len(requests_seen), 2)
            self.assertFalse(cache_path.exists())

    def test_location_cache_requires_refresh_until_cache_exists(self):
        with tempfile.TemporaryDirectory() as tempdir:
            source_path = Path(tempdir) / "2026-05-11T10:00:05.gpx.gz"
            html_path = Path(tempdir) / "2026-05-11T10:00:05.html"
            source_path.write_bytes(gzip.compress(SAMPLE_GPX_XML))
            html_path.write_text("<html></html>", encoding="utf-8")

            self.assertTrue(location_cache_requires_refresh(source_path, html_path))

    def test_location_cache_requires_refresh_accepts_nearby_cached_lake(self):
        with tempfile.TemporaryDirectory() as tempdir:
            source_path = Path(tempdir) / "2026-05-11T10:00:05.gpx.gz"
            html_path = Path(tempdir) / "2026-05-11T10:00:05.html"
            cache_path = default_location_cache_path(source_path)
            source_path.write_bytes(gzip.compress(SAMPLE_GPX_XML))
            cache_path.write_text(
                json.dumps(
                    {
                        "version": 2,
                        "radius_m": 2000,
                        "entries": [
                            {
                                "status": "resolved",
                                "checked_at": "2026-05-11T10:00:05+00:00",
                                "label": "Lake Zurich",
                                "provider": "overpass",
                                "kind": "lake",
                                "center": {"lat": 47.02, "lon": 8.02},
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            html_path.write_text("<html></html>", encoding="utf-8")

            self.assertFalse(location_cache_requires_refresh(source_path, html_path))

    def test_location_cache_requires_refresh_ignores_failed_cache_entries(self):
        with tempfile.TemporaryDirectory() as tempdir:
            source_path = Path(tempdir) / "2026-05-11T10:00:05.gpx.gz"
            html_path = Path(tempdir) / "2026-05-11T10:00:05.html"
            cache_path = default_location_cache_path(source_path)
            source_path.write_bytes(gzip.compress(SAMPLE_GPX_XML))
            cache_path.write_text(
                json.dumps(
                    {
                        "version": 2,
                        "radius_m": 2000,
                        "entries": [
                            {
                                "status": "failed",
                                "checked_at": "2026-05-11T10:00:05+00:00",
                                "center": {"lat": 47.01, "lon": 8.01},
                                "error": "network unavailable",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            html_path.write_text("<html></html>", encoding="utf-8")

            self.assertTrue(location_cache_requires_refresh(source_path, html_path))


if __name__ == "__main__":
    unittest.main()
