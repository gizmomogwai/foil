from __future__ import annotations

from io import BytesIO, StringIO
import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import quote

from server.geocoding import ResolvedTrackLocation, default_location_cache_path
from server.gpx import TrackCenter
from server.main import AppState, create_app

SAMPLE_GPX_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="Foil"
     xmlns="http://www.topografix.com/GPX/1/1"
     xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1"
     xmlns:foil="urn:foil:gpx:1">
  <trk>
    <trkseg>
      <trkpt lat="47.0" lon="8.0">
        <ele>405.0</ele>
        <time>2026-05-11T10:00:05.000Z</time>
        <extensions>
          <gpxtpx:TrackPointExtension>
            <gpxtpx:hr>123</gpxtpx:hr>
          </gpxtpx:TrackPointExtension>
          <foil:samples speedMetersPerSecond="4.0" horizontalAccuracyMeters="5.0">
            <foil:heartRate time="2026-05-11T10:00:04.500Z" bpm="124.0"/>
            <foil:acceleration time="2026-05-11T10:00:05.000Z" x="0.1" y="0.2" z="0.3"/>
          </foil:samples>
        </extensions>
      </trkpt>
    </trkseg>
  </trk>
</gpx>"""

SAMPLE_TRACK_LOCATION = ResolvedTrackLocation(
    label="Lake Zurich",
    provider="overpass",
    kind="lake",
    center=TrackCenter(lat=47.0, lon=8.0),
)
APP_GIT_DESCRIBE = "v0.0.0-19-g47dd767"


def call_app(app, *, method: str, path: str, body: bytes = b"", content_type: str = ""):
    captured: dict[str, object] = {}

    def start_response(status, headers, exc_info=None):
        captured["status"] = status
        captured["headers"] = headers

    environ = {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": "",
        "SERVER_NAME": "localhost",
        "SERVER_PORT": "8080",
        "SERVER_PROTOCOL": "HTTP/1.1",
        "CONTENT_LENGTH": str(len(body)),
        "CONTENT_TYPE": content_type,
        "wsgi.version": (1, 0),
        "wsgi.url_scheme": "http",
        "wsgi.input": BytesIO(body),
        "wsgi.errors": StringIO(),
        "wsgi.multithread": False,
        "wsgi.multiprocess": False,
        "wsgi.run_once": False,
    }

    response_body = b"".join(app(environ, start_response))
    return captured["status"], dict(captured["headers"]), response_body


def make_multipart(
    filename: str, content: bytes, part_content_type: str = "application/octet-stream"
):
    boundary = "----FoilBoundary"
    body = (
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: {part_content_type}\r\n\r\n"
        ).encode("utf-8")
        + content
        + f"\r\n--{boundary}--\r\n".encode("utf-8")
    )
    return body, f"multipart/form-data; boundary={boundary}"


class FoilAppTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.uploads_dir = Path(self.tempdir.name) / "uploads"
        self.error_reports_dir = self.uploads_dir / "error-reports"
        self.uploads_dir.mkdir(parents=True)
        self.error_reports_dir.mkdir()
        self.app = create_app(
            AppState(
                uploads_dir=self.uploads_dir,
                error_reports_dir=self.error_reports_dir,
                app_git_describe=APP_GIT_DESCRIBE,
            )
        )

    def tearDown(self):
        self.tempdir.cleanup()

    def test_index_lists_uploaded_recordings(self):
        oldest_name = "2026-05-03T16:20:47.gpx.gz"
        middle_name = "2026-05-11T10:00:05.gpx.gz"
        newest_name = "2026-05-12T08:15:00.gpx.gz"
        (self.uploads_dir / oldest_name).write_bytes(b"")
        (self.uploads_dir / middle_name).write_bytes(b"")
        (self.uploads_dir / newest_name).write_bytes(b"")
        (self.uploads_dir / "2026-05-03T16:20:47.html").write_text(
            "ignored", encoding="utf-8"
        )
        (self.uploads_dir / "Foil-20260503-162047.gpx.gz").write_bytes(b"legacy")
        (self.error_reports_dir / "2026-05-06T08:21:35-error.txt").write_text(
            "boom", encoding="utf-8"
        )

        status, _, body = call_app(self.app, method="GET", path="/")

        self.assertEqual(status, "200 OK")
        html = body.decode("utf-8")
        self.assertIn("Error reports", html)
        self.assertIn(oldest_name, html)
        self.assertIn(middle_name, html)
        self.assertIn(newest_name, html)
        self.assertLess(html.index(newest_name), html.index(middle_name))
        self.assertLess(html.index(middle_name), html.index(oldest_name))
        self.assertNotIn("Foil-20260503-162047.gpx.gz", html)
        self.assertIn("2026-05-06T08:21:35-error.txt", html)
        self.assertIn('data-theme="zenburn"', html)
        self.assertIn("--zenburn-bg:#3f3f3f", html)
        self.assertIn(f"Foil app version: {APP_GIT_DESCRIBE}", html)
        self.assertIn("2026-05-11T10:00:05.gpx.gz", html)
        self.assertIn(f'/download/{quote(middle_name)}', html)
        self.assertIn(f'/download/plain/{quote(middle_name)}', html)
        self.assertIn(f'/errors/{quote("2026-05-06T08:21:35-error.txt")}', html)
        self.assertIn(f'action="/delete/{quote(oldest_name)}"', html)
        self.assertIn(f"Delete recording {oldest_name}?", html)
        self.assertIn(
            f'action="/delete/error-report/{quote("2026-05-06T08:21:35-error.txt")}"',
            html,
        )
        self.assertNotIn("2026-05-03T16:20:47.html", html)

    def test_api_data_returns_json(self):
        path = self.uploads_dir / "2026-05-11T10:00:05.gpx.gz"
        path.write_bytes(gzip.compress(SAMPLE_GPX_XML))

        status, headers, body = call_app(
            self.app, method="GET", path=f"/api/data/{path.name}"
        )

        self.assertEqual(status, "200 OK")
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
        payload = json.loads(body)
        self.assertEqual(len(payload["locations"]), 1)
        self.assertEqual(payload["heart_rates"][0]["bpm"], 124.0)

    def test_files_endpoint_renders_bokeh_html(self):
        path = self.uploads_dir / "2026-05-11T10:00:05.gpx.gz"
        path.write_bytes(gzip.compress(SAMPLE_GPX_XML))

        with patch(
            "server.plotting.geocoding.resolve_recording_location",
            return_value=SAMPLE_TRACK_LOCATION,
        ):
            status, _, body = call_app(
                self.app, method="GET", path=f"/files/{path.name}"
            )

        self.assertEqual(status, "200 OK")
        html = body.decode("utf-8")
        self.assertIn("https://cdn.bokeh.org/bokeh/release/", html)
        self.assertIn("foil-recording-html-version", html)
        self.assertIn('data-theme="zenburn"', html)
        self.assertIn("#3f3f3f", html)
        self.assertIn("Rough Data", html)
        self.assertIn("Track details", html)
        self.assertIn("Track Map", html)
        self.assertIn('href="/">Back to recordings</a>', html)
        self.assertIn(f'action="/delete/cache/{quote(path.name)}"', html)
        self.assertIn("Delete cached HTML", html)
        self.assertIn("Heart Rate", html)
        self.assertIn("Acceleration Magnitude |a|", html)
        self.assertIn("Details (", html)
        self.assertIn("map marker", html)
        self.assertIn("tile.openstreetmap.org", html)
        self.assertIn("Location", html)
        self.assertIn("Lake Zurich", html)
        self.assertIn(f"Foil app version: {APP_GIT_DESCRIBE}", html)
        self.assertTrue((self.uploads_dir / "2026-05-11T10:00:05.html").exists())

    def test_files_endpoint_refreshes_cached_html_without_map_marker(self):
        path = self.uploads_dir / "2026-05-11T10:00:05.gpx.gz"
        path.write_bytes(gzip.compress(SAMPLE_GPX_XML))
        html_path = self.uploads_dir / "2026-05-11T10:00:05.html"
        html_path.write_text(
            "<html><body>old cached page</body></html>", encoding="utf-8"
        )

        with patch(
            "server.plotting.geocoding.resolve_recording_location",
            return_value=SAMPLE_TRACK_LOCATION,
        ):
            status, _, body = call_app(
                self.app, method="GET", path=f"/files/{path.name}"
            )

        self.assertEqual(status, "200 OK")
        html = body.decode("utf-8")
        self.assertIn("foil-recording-html-version", html)
        self.assertIn('data-theme="zenburn"', html)
        self.assertIn("#3f3f3f", html)
        self.assertIn("Rough Data", html)
        self.assertIn("Track details", html)
        self.assertIn("Track Map", html)
        self.assertIn('href="/">Back to recordings</a>', html)
        self.assertIn("Heart Rate", html)
        self.assertIn("Acceleration Magnitude |a|", html)
        self.assertIn("Details (", html)
        self.assertIn("map marker", html)
        self.assertIn("tile.openstreetmap.org", html)
        self.assertIn("Location", html)
        self.assertIn("Lake Zurich", html)
        self.assertIn(f"Foil app version: {APP_GIT_DESCRIBE}", html)

    def test_upload_accepts_gpx_gz(self):
        body, content_type = make_multipart(
            "2026-05-11T10:00:05.gpx.gz", b"payload", "application/gzip"
        )

        status, headers, _ = call_app(
            self.app,
            method="POST",
            path="/upload",
            body=body,
            content_type=content_type,
        )

        self.assertEqual(status, "303 See Other")
        self.assertEqual(headers["Location"], "/")
        self.assertEqual(
            (self.uploads_dir / "2026-05-11T10:00:05.gpx.gz").read_bytes(), b"payload"
        )

    def test_upload_rejects_legacy_recording_name(self):
        body, content_type = make_multipart(
            "Foil-2026-05-11T10:00:05.gpx.gz", b"payload", "application/gzip"
        )

        status, _, body = call_app(
            self.app,
            method="POST",
            path="/upload",
            body=body,
            content_type=content_type,
        )

        self.assertEqual(status, "400 Bad Request")
        self.assertIn("Only <timestamp>.gpx.gz files accepted", body.decode("utf-8"))

    def test_error_report_upload_rejects_invalid_name(self):
        body, content_type = make_multipart("bad.txt", b"boom", "text/plain")

        status, _, body = call_app(
            self.app,
            method="POST",
            path="/upload/error-report",
            body=body,
            content_type=content_type,
        )

        self.assertEqual(status, "400 Bad Request")
        self.assertIn(
            "Only timestamp-leading or legacy Foil error report .txt files accepted",
            body.decode("utf-8"),
        )

    def test_error_report_page_renders_text(self):
        name = "2026-05-06T08:21:35-error.txt"
        (self.error_reports_dir / name).write_text(
            "boom\nstack trace", encoding="utf-8"
        )

        status, headers, body = call_app(self.app, method="GET", path=f"/errors/{name}")

        self.assertEqual(status, "200 OK")
        self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
        html = body.decode("utf-8")
        self.assertIn('data-theme="zenburn"', html)
        self.assertIn("boom", html)
        self.assertIn("stack trace", html)
        self.assertIn(f"/download/error-report/{quote(name)}", html)
        self.assertIn(f"Foil app version: {APP_GIT_DESCRIBE}", html)

    def test_error_report_download_returns_plain_text(self):
        name = "2026-05-06T08:21:35-error.txt"
        payload = b"boom\nstack trace"
        (self.error_reports_dir / name).write_bytes(payload)

        status, headers, body = call_app(
            self.app, method="GET", path=f"/download/error-report/{name}"
        )

        self.assertEqual(status, "200 OK")
        self.assertEqual(headers["Content-Type"], "text/plain; charset=utf-8")
        self.assertEqual(body, payload)

    def test_plain_recording_download_streams_gzip_encoded_gpx(self):
        name = "2026-05-11T10:00:05.gpx.gz"
        payload = gzip.compress(SAMPLE_GPX_XML)
        (self.uploads_dir / name).write_bytes(payload)

        status, headers, body = call_app(
            self.app, method="GET", path=f"/download/plain/{name}"
        )

        self.assertEqual(status, "200 OK")
        self.assertEqual(headers["Content-Type"], "application/gpx+xml; charset=utf-8")
        self.assertEqual(headers["Content-Encoding"], "gzip")
        self.assertEqual(
            headers["Content-Disposition"],
            'attachment; filename="2026-05-11T10:00:05.gpx"',
        )
        self.assertEqual(body, payload)

    def test_delete_recording_removes_gpx_and_html_but_keeps_shared_location_cache(
        self,
    ):
        name = "2026-05-11T10:00:05.gpx.gz"
        path = self.uploads_dir / name
        html_path = self.uploads_dir / "2026-05-11T10:00:05.html"
        location_cache_path = default_location_cache_path(path)
        path.write_bytes(b"payload")
        html_path.write_text("cached", encoding="utf-8")
        location_cache_path.write_text('{"cached":true}', encoding="utf-8")

        status, headers, body = call_app(
            self.app, method="POST", path=f"/delete/{name}"
        )

        self.assertEqual(status, "303 See Other")
        self.assertEqual(headers["Location"], "/")
        self.assertEqual(body, b"")
        self.assertFalse(path.exists())
        self.assertFalse(html_path.exists())
        self.assertTrue(location_cache_path.exists())

    def test_delete_recording_cache_removes_html_but_keeps_recording_and_shared_cache(
        self,
    ):
        name = "2026-05-11T10:00:05.gpx.gz"
        path = self.uploads_dir / name
        html_path = self.uploads_dir / "2026-05-11T10:00:05.html"
        location_cache_path = default_location_cache_path(path)
        path.write_bytes(b"payload")
        html_path.write_text("cached", encoding="utf-8")
        location_cache_path.write_text('{"cached":true}', encoding="utf-8")

        status, headers, body = call_app(
            self.app, method="POST", path=f"/delete/cache/{name}"
        )

        self.assertEqual(status, "303 See Other")
        self.assertEqual(headers["Location"], "/")
        self.assertEqual(body, b"")
        self.assertTrue(path.exists())
        self.assertFalse(html_path.exists())
        self.assertTrue(location_cache_path.exists())

    def test_delete_error_report_removes_file(self):
        name = "2026-05-06T08:21:35-error.txt"
        path = self.error_reports_dir / name
        path.write_text("boom", encoding="utf-8")

        status, headers, body = call_app(
            self.app, method="POST", path=f"/delete/error-report/{name}"
        )

        self.assertEqual(status, "303 See Other")
        self.assertEqual(headers["Location"], "/")
        self.assertEqual(body, b"")
        self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
