from __future__ import annotations

from io import BytesIO, StringIO
import gzip
import json
from pathlib import Path
import tempfile
import unittest

from server.main import AppState, FoilApp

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


def call_app(app: FoilApp, *, method: str, path: str, body: bytes = b"", content_type: str = ""):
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


def make_multipart(filename: str, content: bytes, part_content_type: str = "application/octet-stream"):
    boundary = "----FoilBoundary"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: {part_content_type}\r\n\r\n"
    ).encode("utf-8") + content + f"\r\n--{boundary}--\r\n".encode("utf-8")
    return body, f"multipart/form-data; boundary={boundary}"


class FoilAppTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.uploads_dir = Path(self.tempdir.name) / "uploads"
        self.error_reports_dir = self.uploads_dir / "error-reports"
        self.uploads_dir.mkdir(parents=True)
        self.error_reports_dir.mkdir()
        self.app = FoilApp(AppState(uploads_dir=self.uploads_dir, error_reports_dir=self.error_reports_dir))

    def tearDown(self):
        self.tempdir.cleanup()

    def test_index_lists_uploaded_recordings(self):
        (self.uploads_dir / "Foil-20260503-162047.gpx.gz").write_bytes(b"")
        (self.uploads_dir / "Foil-20260503-162047.html").write_text("ignored", encoding="utf-8")

        status, _, body = call_app(self.app, method="GET", path="/")

        self.assertEqual(status, "200 OK")
        html = body.decode("utf-8")
        self.assertIn("Foil-20260503-162047.gpx.gz", html)
        self.assertNotIn("Foil-20260503-162047.html", html)

    def test_api_data_returns_json(self):
        path = self.uploads_dir / "Foil-2026-05-11T10:00:05.gpx.gz"
        path.write_bytes(gzip.compress(SAMPLE_GPX_XML))

        status, headers, body = call_app(self.app, method="GET", path=f"/api/data/{path.name}")

        self.assertEqual(status, "200 OK")
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
        payload = json.loads(body)
        self.assertEqual(len(payload["locations"]), 1)
        self.assertEqual(payload["heart_rates"][0]["bpm"], 124.0)

    def test_files_endpoint_renders_bokeh_html(self):
        path = self.uploads_dir / "Foil-2026-05-11T10:00:05.gpx.gz"
        path.write_bytes(gzip.compress(SAMPLE_GPX_XML))

        status, _, body = call_app(self.app, method="GET", path=f"/files/{path.name}")

        self.assertEqual(status, "200 OK")
        html = body.decode("utf-8")
        self.assertIn("https://cdn.bokeh.org/bokeh/release/", html)
        self.assertTrue((self.uploads_dir / "Foil-2026-05-11T10:00:05.html").exists())

    def test_upload_accepts_gpx_gz(self):
        body, content_type = make_multipart("Foil-2026-05-11T10:00:05.gpx.gz", b"payload", "application/gzip")

        status, headers, _ = call_app(self.app, method="POST", path="/upload", body=body, content_type=content_type)

        self.assertEqual(status, "303 See Other")
        self.assertEqual(headers["Location"], "/")
        self.assertEqual((self.uploads_dir / "Foil-2026-05-11T10:00:05.gpx.gz").read_bytes(), b"payload")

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
        self.assertIn("Only timestamp-leading or legacy Foil error report .txt files accepted", body.decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
