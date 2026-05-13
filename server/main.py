#!/usr/bin/env python3
from __future__ import annotations

import argparse
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from html import escape
from http import HTTPStatus
import json
import logging
from pathlib import Path
from socketserver import ThreadingMixIn
from typing import Callable
from urllib.parse import quote, unquote
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

try:
    from . import gpx, plotting
    from .gpx import load_recording
    from .plotting import default_html_output_path, write_recording_html
except ImportError:  # pragma: no cover - allows `python server/main.py`
    import gpx
    import plotting
    from gpx import load_recording
    from plotting import default_html_output_path, write_recording_html

LOGGER = logging.getLogger("foil_server")

COMMON_STYLE = """<style>
*{box-sizing:border-box}
body{font-family:system-ui,sans-serif;margin:0;padding:16px 20px;background:#0f0f0f;color:#e0e0e0}
h1,h2{margin:0 0 12px}
h2{font-size:1em;color:#aaa;margin-top:24px}
table{width:100%;border-collapse:collapse;margin-bottom:16px}
th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #2a2a2a}
th{font-size:0.8em;color:#888}
.empty{color:#666;font-style:italic}
a{color:#58a6ff}
a:hover{text-decoration:none}
.btn{display:inline-block;padding:3px 10px;border-radius:4px;background:#1f6feb;color:#fff;text-decoration:none;font-size:0.85em}
.btn:hover{background:#388bfd}
.btn.secondary{background:#21262d;color:#c9d1d9}
.btn.secondary:hover{background:#30363d}
form{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
input[type=file]{color:#e0e0e0}
button{padding:6px 14px;background:#1f6feb;color:#fff;border:none;border-radius:4px;cursor:pointer}
button:hover{background:#388bfd}
</style>"""


@dataclass(slots=True, frozen=True)
class AppState:
    uploads_dir: Path
    error_reports_dir: Path


@dataclass(slots=True, frozen=True)
class HttpResponse:
    status: str
    headers: list[tuple[str, str]]
    body: bytes


class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class FoilApp:
    def __init__(self, state: AppState):
        self.state = state

    def __call__(self, environ, start_response):
        response = self._route(environ)
        start_response(response.status, response.headers)
        return [response.body]

    def _route(self, environ) -> HttpResponse:
        method = environ.get("REQUEST_METHOD", "GET").upper()
        path = environ.get("PATH_INFO", "/")

        if method == "GET" and path == "/":
            return _html_response(render_index(list_files(self.state.uploads_dir)))

        if method == "POST" and path == "/upload":
            return self._save_upload(
                environ=environ,
                destination_dir=self.state.uploads_dir,
                fallback_name="upload.gpx.gz",
                invalid_message="Only .gpx.gz files accepted",
                upload_label="recording",
                is_valid_name=lambda name: name.endswith(".gpx.gz"),
            )

        if method == "POST" and path == "/upload/error-report":
            return self._save_upload(
                environ=environ,
                destination_dir=self.state.error_reports_dir,
                fallback_name="1970-01-01T00:00:00-error.txt",
                invalid_message="Only timestamp-leading or legacy Foil error report .txt files accepted",
                upload_label="error report",
                is_valid_name=is_error_report_file_name,
            )

        if method == "GET" and path.startswith("/files/"):
            return self._recording_html(path.removeprefix("/files/"))

        if method == "GET" and path.startswith("/download/"):
            return self._download_file(path.removeprefix("/download/"))

        if method == "GET" and path.startswith("/api/data/"):
            return self._recording_json(path.removeprefix("/api/data/"))

        return _text_response(HTTPStatus.NOT_FOUND, "Not found")

    def _recording_html(self, raw_name: str) -> HttpResponse:
        safe_name = _sanitize_recording_name(raw_name)
        if safe_name is None:
            return _text_response(HTTPStatus.NOT_FOUND, "File not found")

        source_path = self.state.uploads_dir / safe_name
        if not source_path.exists():
            return _text_response(HTTPStatus.NOT_FOUND, "File not found")

        html_path = default_html_output_path(source_path)
        if _is_stale(html_path, source_path, Path(plotting.__file__), Path(gpx.__file__)):
            try:
                write_recording_html(source_path, output_path=html_path, title=source_path.name)
            except (OSError, ValueError) as exc:
                return _text_response(HTTPStatus.INTERNAL_SERVER_ERROR, f"Render error: {exc}")

        return _html_response(html_path.read_text(encoding="utf-8"))

    def _download_file(self, raw_name: str) -> HttpResponse:
        safe_name = _sanitize_recording_name(raw_name)
        if safe_name is None:
            return _text_response(HTTPStatus.NOT_FOUND, "File not found")

        path = self.state.uploads_dir / safe_name
        if not path.exists():
            return _text_response(HTTPStatus.NOT_FOUND, "File not found")

        if safe_name.endswith(".gz"):
            content_type = "application/gzip"
        else:
            content_type = "application/gpx+xml"

        body = path.read_bytes()
        return HttpResponse(
            status=_status_line(HTTPStatus.OK),
            headers=[
                ("Content-Type", content_type),
                ("Content-Disposition", f'attachment; filename="{safe_name}"'),
                ("Content-Length", str(len(body))),
            ],
            body=body,
        )

    def _recording_json(self, raw_name: str) -> HttpResponse:
        safe_name = _sanitize_recording_name(raw_name)
        if safe_name is None:
            return _text_response(HTTPStatus.NOT_FOUND, "File not found")

        path = self.state.uploads_dir / safe_name
        if not path.exists():
            return _text_response(HTTPStatus.NOT_FOUND, "File not found")

        try:
            recording = load_recording(path)
        except (OSError, ValueError) as exc:
            return _text_response(HTTPStatus.INTERNAL_SERVER_ERROR, f"Parse error: {exc}")

        body = json.dumps(recording.to_json(), separators=(",", ":")).encode("utf-8")
        return HttpResponse(
            status=_status_line(HTTPStatus.OK),
            headers=[
                ("Content-Type", "application/json; charset=utf-8"),
                ("Content-Length", str(len(body))),
            ],
            body=body,
        )

    def _save_upload(
        self,
        *,
        environ,
        destination_dir: Path,
        fallback_name: str,
        invalid_message: str,
        upload_label: str,
        is_valid_name: Callable[[str], bool],
    ) -> HttpResponse:
        try:
            raw_name, body = _read_upload(environ)
        except ValueError as exc:
            return _text_response(HTTPStatus.BAD_REQUEST, str(exc))

        safe_name = Path(raw_name or fallback_name).name or fallback_name
        if not is_valid_name(safe_name):
            return _text_response(HTTPStatus.BAD_REQUEST, invalid_message)

        destination = destination_dir / safe_name
        try:
            destination.write_bytes(body)
        except OSError as exc:
            return _text_response(HTTPStatus.INTERNAL_SERVER_ERROR, f"Write failed: {exc}")

        LOGGER.info("Uploaded %s %s (%s bytes)", upload_label, safe_name, len(body))
        return HttpResponse(
            status=_status_line(HTTPStatus.SEE_OTHER),
            headers=[("Location", "/"), ("Content-Length", "0")],
            body=b"",
        )


def render_index(files: list[str]) -> str:
    if files:
        rows = "\n".join(
            f"""<tr>
  <td><a href="/files/{quote(file_name)}">{escape(file_name)}</a></td>
  <td><a class="btn" href="/files/{quote(file_name)}">View</a></td>
  <td><a class="btn secondary" href="/download/{quote(file_name)}">Download</a></td>
</tr>"""
            for file_name in files
        )
    else:
        rows = '<tr><td colspan="3" class="empty">No recordings yet. Upload one below.</td></tr>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Foil Recordings</title>
{COMMON_STYLE}
</head>
<body>
<h1>🏃 Foil Recordings</h1>
<table>
<thead><tr><th>File</th><th></th><th></th></tr></thead>
<tbody>{rows}</tbody>
</table>

<h2>Upload a recording</h2>
<form method="post" action="/upload" enctype="multipart/form-data">
  <input type="file" name="file" accept=".gpx.gz" required>
  <button type="submit">Upload</button>
</form>

<h2>Upload an error report</h2>
<form method="post" action="/upload/error-report" enctype="multipart/form-data">
  <input type="file" name="file" accept=".txt,text/plain" required>
  <button type="submit">Upload</button>
</form>
<p style="color:#888">Accepted filenames: <code>2026-05-06T08:21:35-error.txt</code> (legacy <code>Foil-error-2026-05-06T08:21:35.txt</code> still accepted). Error reports are stored separately from recordings.</p>
</body>
</html>"""


def list_files(directory: Path) -> list[str]:
    files = [path.name for path in directory.iterdir() if path.is_file() and path.name.endswith(".gpx.gz")]
    return sorted(files, reverse=True)


def is_error_report_file_name(name: str) -> bool:
    return is_timestamp_leading_error_report_file_name(name) or is_legacy_error_report_file_name(name)


def is_timestamp_leading_error_report_file_name(name: str) -> bool:
    stem = name.removesuffix("-error.txt")
    return stem != name and is_iso_file_timestamp(stem)


def is_legacy_error_report_file_name(name: str) -> bool:
    prefix = "Foil-error-"
    suffix = ".txt"
    if not name.startswith(prefix) or not name.endswith(suffix):
        return False
    return is_iso_file_timestamp(name[len(prefix) : -len(suffix)])


def is_iso_file_timestamp(value: str) -> bool:
    if len(value) != 19:
        return False

    for index, char in enumerate(value):
        if index in (4, 7):
            if char != "-":
                return False
        elif index == 10:
            if char != "T":
                return False
        elif index in (13, 16):
            if char != ":":
                return False
        elif not char.isdigit():
            return False

    return True


def _read_upload(environ) -> tuple[str | None, bytes]:
    content_type = environ.get("CONTENT_TYPE", "")
    if not content_type.startswith("multipart/form-data"):
        raise ValueError("Expected multipart/form-data")

    try:
        content_length = int(environ.get("CONTENT_LENGTH") or "0")
    except ValueError as exc:
        raise ValueError("Invalid Content-Length") from exc

    body = environ["wsgi.input"].read(content_length)
    message = BytesParser(policy=policy.default).parsebytes(
        f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + body
    )
    if not message.is_multipart():
        raise ValueError("No file field found")

    for part in message.iter_parts():
        if part.get_content_disposition() != "form-data":
            continue
        if part.get_param("name", header="content-disposition") != "file":
            continue
        payload = part.get_payload(decode=True)
        return (part.get_filename(), payload or b"")

    raise ValueError("No file field found")


def _sanitize_recording_name(raw_name: str) -> str | None:
    name = unquote(raw_name)
    if not name or "/" in name or "\\" in name or name in {".", ".."}:
        return None
    if name != Path(name).name:
        return None
    if not (name.endswith(".gpx.gz") or name.endswith(".gpx")):
        return None
    return name


def _is_stale(output_path: Path, *inputs: Path) -> bool:
    if not output_path.exists():
        return True
    output_mtime = output_path.stat().st_mtime
    return any(path.exists() and path.stat().st_mtime > output_mtime for path in inputs)


def _status_line(status: HTTPStatus) -> str:
    return f"{status.value} {status.phrase}"


def _text_response(status: HTTPStatus, text: str) -> HttpResponse:
    body = text.encode("utf-8")
    return HttpResponse(
        status=_status_line(status),
        headers=[
            ("Content-Type", "text/plain; charset=utf-8"),
            ("Content-Length", str(len(body))),
        ],
        body=body,
    )


def _html_response(html: str) -> HttpResponse:
    body = html.encode("utf-8")
    return HttpResponse(
        status=_status_line(HTTPStatus.OK),
        headers=[
            ("Content-Type", "text/html; charset=utf-8"),
            ("Content-Length", str(len(body))),
        ],
        body=body,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="foil-server", description="Foil GPX recording server")
    parser.add_argument("--uploads-dir", type=Path, default=Path("./uploads"), help="Directory where uploaded files are stored")
    parser.add_argument("--port", type=int, default=8080, help="TCP port to listen on")
    return parser.parse_args()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = parse_args()

    uploads_dir = args.uploads_dir.expanduser()
    error_reports_dir = uploads_dir / "error-reports"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    error_reports_dir.mkdir(parents=True, exist_ok=True)

    state = AppState(
        uploads_dir=uploads_dir.resolve(),
        error_reports_dir=error_reports_dir.resolve(),
    )
    LOGGER.info("Uploads directory: %s", state.uploads_dir)
    LOGGER.info("Error reports directory: %s", state.error_reports_dir)

    app = FoilApp(state)
    with make_server(
        "0.0.0.0",
        args.port,
        app,
        server_class=ThreadingWSGIServer,
        handler_class=WSGIRequestHandler,
    ) as httpd:
        LOGGER.info("Foil server listening on http://0.0.0.0:%s", args.port)
        httpd.serve_forever()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
