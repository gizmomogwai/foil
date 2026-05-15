#!/usr/bin/env python3
from __future__ import annotations

import argparse
from dataclasses import dataclass
from html import escape
from http import HTTPStatus
import json
import logging
from pathlib import Path
from socketserver import ThreadingMixIn
from typing import Callable
from urllib.parse import quote, unquote
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from bottle import Bottle, HTTPResponse, request, template

from . import geocoding, gpx, plotting
from .gpx import load_recording
from .plotting import default_html_output_path, write_recording_html

LOGGER = logging.getLogger("foil_server")
VIEWS_DIR = Path(__file__).with_name("views")

COMMON_STYLE = """<style>
:root{
  color-scheme:dark;
  --zenburn-bg:#3f3f3f;
  --zenburn-surface:#4f4f4f;
  --zenburn-surface-alt:#2b2b2b;
  --zenburn-border:#709080;
  --zenburn-fg:#dcdccc;
  --zenburn-muted:#8f8f8f;
  --zenburn-link:#8cd0d3;
  --zenburn-link-hover:#93e0e3;
  --zenburn-highlight:#f0dfaf;
  --zenburn-primary:#7f9f7f;
  --zenburn-primary-hover:#8fb28f;
  --zenburn-primary-border:#6f8f6f;
  --zenburn-danger:#cc9393;
  --zenburn-danger-hover:#dca3a3;
}
*{box-sizing:border-box}
html,body{min-height:100%}
body[data-theme="zenburn"]{font-family:system-ui,sans-serif;margin:0;padding:16px 20px;background:var(--zenburn-bg);color:var(--zenburn-fg);line-height:1.5}
h1,h2{margin:0 0 12px}
h1{color:var(--zenburn-highlight)}
h2{font-size:1em;color:var(--zenburn-link);margin-top:24px}
table{width:100%;border-collapse:collapse;margin-bottom:16px;background:var(--zenburn-surface-alt);border:1px solid var(--zenburn-border)}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid rgba(112,144,128,0.45)}
tbody tr:hover{background:rgba(127,159,127,0.14)}
th{font-size:0.8em;color:var(--zenburn-muted);letter-spacing:0.03em;text-transform:uppercase}
.empty{color:var(--zenburn-muted);font-style:italic}
a{color:var(--zenburn-link)}
a:hover{color:var(--zenburn-link-hover);text-decoration:none}
.btn{display:inline-block;padding:4px 12px;border:1px solid var(--zenburn-primary-border);border-radius:6px;background:var(--zenburn-primary);color:#1f1f1f;text-decoration:none;font-size:0.85em;font-weight:600}
.btn:hover{background:var(--zenburn-primary-hover)}
.btn.secondary{background:var(--zenburn-surface);border-color:var(--zenburn-border);color:var(--zenburn-fg)}
.btn.secondary:hover{background:#5f5f5f}
.danger{background:var(--zenburn-danger);border:1px solid #bc7f7f;color:#1f1f1f}
.danger:hover{background:var(--zenburn-danger-hover)}
form{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
input[type=file]{color:var(--zenburn-fg)}
input[type=file]::file-selector-button{margin-right:10px;padding:6px 12px;border:1px solid var(--zenburn-border);border-radius:6px;background:var(--zenburn-surface);color:var(--zenburn-fg);cursor:pointer}
input[type=file]::file-selector-button:hover{background:#5f5f5f}
button{padding:6px 14px;background:var(--zenburn-primary);color:#1f1f1f;border:1px solid var(--zenburn-primary-border);border-radius:6px;cursor:pointer;font-weight:600}
button:hover{background:var(--zenburn-primary-hover)}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--zenburn-surface-alt);border:1px solid var(--zenburn-border);border-radius:8px;padding:12px}
code{padding:0.1em 0.35em;background:#5f5f5f;border-radius:4px;color:var(--zenburn-highlight)}
.note{color:var(--zenburn-muted)}
</style>"""


@dataclass(slots=True, frozen=True)
class AppState:
    uploads_dir: Path
    error_reports_dir: Path


class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


def create_app(state: AppState) -> Bottle:
    app = Bottle()

    @app.get("/")
    def index() -> HTTPResponse:
        return html_response(
            render_template(
                "index.tpl",
                common_style=COMMON_STYLE,
                recordings=list_files(state.uploads_dir),
                error_reports=list_error_reports(state.error_reports_dir),
                quote=quote,
                render_delete_form=render_delete_form,
            )
        )

    @app.post("/upload")
    def upload_recording() -> HTTPResponse:
        return save_upload(
            destination_dir=state.uploads_dir,
            fallback_name="upload.gpx.gz",
            invalid_message="Only <timestamp>.gpx.gz files accepted",
            upload_label="recording",
            is_valid_name=is_recording_file_name,
        )

    @app.post("/upload/error-report")
    def upload_error_report() -> HTTPResponse:
        return save_upload(
            destination_dir=state.error_reports_dir,
            fallback_name="1970-01-01T00:00:00-error.txt",
            invalid_message="Only timestamp-leading or legacy Foil error report .txt files accepted",
            upload_label="error report",
            is_valid_name=is_error_report_file_name,
        )

    @app.post("/delete/error-report/<raw_name:path>")
    def delete_error_report(raw_name: str) -> HTTPResponse:
        resolved = resolve_error_report_path(state, raw_name)
        if resolved is None:
            return text_response(HTTPStatus.NOT_FOUND, "File not found")

        _, path = resolved
        try:
            path.unlink()
        except OSError as exc:
            return text_response(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"Delete failed: {exc}"
            )

        return redirect_home()

    @app.post("/delete/cache/<raw_name:path>")
    def delete_recording_cache(raw_name: str) -> HTTPResponse:
        resolved = resolve_recording_path(state, raw_name)
        if resolved is None:
            return text_response(HTTPStatus.NOT_FOUND, "File not found")

        _, path = resolved
        try:
            delete_recording_cache_files(path)
        except OSError as exc:
            return text_response(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"Delete failed: {exc}"
            )

        return redirect_home()

    @app.post("/delete/<raw_name:path>")
    def delete_recording(raw_name: str) -> HTTPResponse:
        resolved = resolve_recording_path(state, raw_name)
        if resolved is None:
            return text_response(HTTPStatus.NOT_FOUND, "File not found")

        _, path = resolved
        try:
            path.unlink()
            delete_recording_cache_files(path)
        except OSError as exc:
            return text_response(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"Delete failed: {exc}"
            )

        return redirect_home()

    @app.get("/files/<raw_name:path>")
    def recording_html(raw_name: str) -> HTTPResponse:
        resolved = resolve_recording_path(state, raw_name)
        if resolved is None:
            return text_response(HTTPStatus.NOT_FOUND, "File not found")

        _, source_path = resolved
        html_path = default_html_output_path(source_path)
        if (
            is_stale(
                html_path,
                source_path,
                Path(plotting.__file__),
                Path(gpx.__file__),
                Path(geocoding.__file__),
            )
            or recording_html_cache_is_outdated(html_path)
            or geocoding.location_cache_requires_refresh(source_path, html_path)
        ):
            try:
                write_recording_html(
                    source_path, output_path=html_path, title=source_path.name
                )
            except (OSError, ValueError) as exc:
                return text_response(
                    HTTPStatus.INTERNAL_SERVER_ERROR, f"Render error: {exc}"
                )

        try:
            return html_response(html_path.read_text(encoding="utf-8"))
        except OSError as exc:
            return text_response(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"Read failed: {exc}"
            )

    @app.get("/errors/<raw_name:path>")
    def error_report_html(raw_name: str) -> HTTPResponse:
        resolved = resolve_error_report_path(state, raw_name)
        if resolved is None:
            return text_response(HTTPStatus.NOT_FOUND, "File not found")

        safe_name, path = resolved
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return text_response(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"Read failed: {exc}"
            )

        return html_response(render_error_report(safe_name, content))

    @app.get("/download/error-report/<raw_name:path>")
    def download_error_report(raw_name: str) -> HTTPResponse:
        resolved = resolve_error_report_path(state, raw_name)
        if resolved is None:
            return text_response(HTTPStatus.NOT_FOUND, "File not found")

        safe_name, path = resolved
        try:
            body = path.read_bytes()
        except OSError as exc:
            return text_response(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"Read failed: {exc}"
            )

        return download_response(
            safe_name=safe_name,
            body=body,
            content_type="text/plain; charset=utf-8",
        )

    @app.get("/download/<raw_name:path>")
    def download_recording(raw_name: str) -> HTTPResponse:
        resolved = resolve_recording_path(state, raw_name)
        if resolved is None:
            return text_response(HTTPStatus.NOT_FOUND, "File not found")

        safe_name, path = resolved
        try:
            body = path.read_bytes()
        except OSError as exc:
            return text_response(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"Read failed: {exc}"
            )

        return download_response(
            safe_name=safe_name,
            body=body,
            content_type=(
                "application/gzip"
                if safe_name.endswith(".gz")
                else "application/gpx+xml"
            ),
        )

    @app.get("/api/data/<raw_name:path>")
    def recording_json(raw_name: str) -> HTTPResponse:
        resolved = resolve_recording_path(state, raw_name)
        if resolved is None:
            return text_response(HTTPStatus.NOT_FOUND, "File not found")

        _, path = resolved
        try:
            recording = load_recording(path)
        except (OSError, ValueError) as exc:
            return text_response(
                HTTPStatus.INTERNAL_SERVER_ERROR, f"Parse error: {exc}"
            )

        return json_response(recording.to_json())

    return app


def render_error_report(file_name: str, content: str) -> str:
    return render_template(
        "error_report.tpl",
        common_style=COMMON_STYLE,
        file_name=file_name,
        content=content,
        download_url=f"/download/error-report/{quote(file_name)}",
    )


def render_template(template_name: str, **kwargs) -> str:
    return template(template_name, template_lookup=[str(VIEWS_DIR)], **kwargs)


def render_delete_form(action: str, confirm_message: str | None = None) -> str:
    onsubmit = ""
    if confirm_message is not None:
        confirm_js = escape(
            f"return confirm({json.dumps(confirm_message)})", quote=True
        )
        onsubmit = f' onsubmit="{confirm_js}"'
    return f'<form method="post" action="{action}"{onsubmit}><button type="submit" class="danger">Delete</button></form>'


def save_upload(
    *,
    destination_dir: Path,
    fallback_name: str,
    invalid_message: str,
    upload_label: str,
    is_valid_name: Callable[[str], bool],
) -> HTTPResponse:
    content_type = request.environ.get("CONTENT_TYPE", "")
    if not content_type.startswith("multipart/form-data"):
        return text_response(HTTPStatus.BAD_REQUEST, "Expected multipart/form-data")

    upload = request.files.get("file")
    if upload is None:
        return text_response(HTTPStatus.BAD_REQUEST, "No file field found")

    raw_name = getattr(upload, "raw_filename", None) or upload.filename
    safe_name = Path(raw_name or fallback_name).name or fallback_name
    if not is_valid_name(safe_name):
        return text_response(HTTPStatus.BAD_REQUEST, invalid_message)

    try:
        body = upload.file.read()
    except OSError as exc:
        return text_response(HTTPStatus.INTERNAL_SERVER_ERROR, f"Read failed: {exc}")

    destination = destination_dir / safe_name
    try:
        destination.write_bytes(body)
    except OSError as exc:
        return text_response(HTTPStatus.INTERNAL_SERVER_ERROR, f"Write failed: {exc}")

    LOGGER.info("Uploaded %s %s (%s bytes)", upload_label, safe_name, len(body))
    return redirect_home()


def resolve_recording_path(state: AppState, raw_name: str) -> tuple[str, Path] | None:
    return resolve_existing_path(raw_name, state.uploads_dir, is_recording_file_name)


def resolve_error_report_path(
    state: AppState, raw_name: str
) -> tuple[str, Path] | None:
    return resolve_existing_path(
        raw_name, state.error_reports_dir, is_error_report_file_name
    )


def resolve_existing_path(
    raw_name: str,
    directory: Path,
    is_valid_name: Callable[[str], bool],
) -> tuple[str, Path] | None:
    safe_name = sanitize_name(raw_name, is_valid_name)
    if safe_name is None:
        return None

    path = directory / safe_name
    if not path.exists():
        return None

    return safe_name, path


def list_files(directory: Path) -> list[str]:
    files = [
        path.name
        for path in directory.iterdir()
        if path.is_file() and is_recording_file_name(path.name)
    ]
    return sorted(files, reverse=True)


def is_recording_file_name(name: str) -> bool:
    stem = name.removesuffix(".gpx.gz")
    return stem != name and is_iso_file_timestamp(stem)


def list_error_reports(directory: Path) -> list[str]:
    files = [
        path.name
        for path in directory.iterdir()
        if path.is_file() and is_error_report_file_name(path.name)
    ]
    return sorted(files, reverse=True)


def is_error_report_file_name(name: str) -> bool:
    return is_timestamp_leading_error_report_file_name(
        name
    ) or is_legacy_error_report_file_name(name)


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


def sanitize_name(raw_name: str, is_valid_name: Callable[[str], bool]) -> str | None:
    name = unquote(raw_name)
    if not name or "/" in name or "\\" in name or name in {".", ".."}:
        return None
    if name != Path(name).name:
        return None
    if not is_valid_name(name):
        return None
    return name


def is_stale(output_path: Path, *inputs: Path) -> bool:
    if not output_path.exists():
        return True
    output_mtime = output_path.stat().st_mtime
    return any(path.exists() and path.stat().st_mtime > output_mtime for path in inputs)


def recording_html_cache_is_outdated(output_path: Path) -> bool:
    if not output_path.exists():
        return True

    try:
        with output_path.open("r", encoding="utf-8", errors="ignore") as handle:
            head = handle.read(8192)
    except OSError:
        return True

    return plotting.RECORDING_HTML_VERSION_MARKER not in head


def recording_cache_paths(source_path: Path) -> tuple[Path, ...]:
    return (
        default_html_output_path(source_path),
        geocoding.default_location_cache_path(source_path),
    )


def delete_recording_cache_files(source_path: Path) -> None:
    for cache_path in recording_cache_paths(source_path):
        if cache_path.exists():
            cache_path.unlink()


def text_response(status: HTTPStatus, text: str) -> HTTPResponse:
    return HTTPResponse(
        body=text,
        status=status.value,
        headers={"Content-Type": "text/plain; charset=utf-8"},
    )


def html_response(html: str) -> HTTPResponse:
    return HTTPResponse(
        body=html,
        status=HTTPStatus.OK.value,
        headers={"Content-Type": "text/html; charset=utf-8"},
    )


def json_response(payload: dict[str, object]) -> HTTPResponse:
    return HTTPResponse(
        body=json.dumps(payload, separators=(",", ":")),
        status=HTTPStatus.OK.value,
        headers={"Content-Type": "application/json; charset=utf-8"},
    )


def download_response(
    *, safe_name: str, body: bytes, content_type: str
) -> HTTPResponse:
    return HTTPResponse(
        body=body,
        status=HTTPStatus.OK.value,
        headers={
            "Content-Type": content_type,
            "Content-Disposition": f'attachment; filename="{safe_name}"',
        },
    )


def redirect_home() -> HTTPResponse:
    return HTTPResponse(
        body="",
        status=HTTPStatus.SEE_OTHER.value,
        headers={"Location": "/"},
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="foil-server", description="Foil GPX recording server"
    )
    parser.add_argument(
        "--uploads-dir",
        type=Path,
        default=Path("./uploads"),
        help="Directory where uploaded files are stored",
    )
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

    app = create_app(state)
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
