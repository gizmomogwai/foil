#!/usr/bin/env python3
from __future__ import annotations

import argparse
from dataclasses import dataclass
from html import escape
from http import HTTPStatus
import json
import logging
import subprocess
import tempfile
from pathlib import Path
from socketserver import ThreadingMixIn
from typing import Callable, Iterable
from urllib.parse import quote, unquote
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from bottle import Bottle, HTTPResponse, request, template

from . import geocoding, gpx, plotting, zenburn
from .gpx import load_recording
from .plotting import default_html_output_path, write_recording_html

LOGGER = logging.getLogger("foil_server")
VIEWS_DIR = Path(__file__).with_name("views")


@dataclass(slots=True, frozen=True)
class AppState:
    uploads_dir: Path
    error_reports_dir: Path
    app_git_describe: str


class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class LoggingWSGIRequestHandler(WSGIRequestHandler):
    """WSGIRequestHandler that logs request start and low-level errors.

    Logs client addr at start of handling. Catches OSError during
    request processing to ensure client addr appears in logs when
    socket errors occur before WSGI app invoked.
    """

    def handle(self) -> None:
        try:
            host, port = self.client_address
            LOGGER.info("Request start from %s:%s", host, port)
            super().handle()
            LOGGER.info("Request finished")
        except OSError:
            try:
                host, port = self.client_address
                LOGGER.exception("Request processing error from %s:%s", host, port)
            except Exception:
                LOGGER.exception("Request processing error from unknown client")
            return


def create_app(state: AppState) -> Bottle:
    app = Bottle()

    @app.hook("before_request")
    def log_request_start():
        LOGGER.info("%s %s", request.method, request.path)

    @app.get("/")
    def index() -> HTTPResponse:
        return html_response(
            render_template(
                "index.tpl",
                recordings=list_files(state.uploads_dir),
                error_reports=list_error_reports(state.error_reports_dir),
                quote=quote,
                render_delete_form=render_delete_form,
                app_git_describe=state.app_git_describe,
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
            or recording_html_cache_is_outdated(html_path, state.app_git_describe)
            or geocoding.location_cache_requires_refresh(source_path, html_path)
        ):
            try:
                write_recording_html(
                    source_path,
                    output_path=html_path,
                    title=source_path.name,
                    app_git_describe=state.app_git_describe,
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

        return html_response(
            render_error_report(safe_name, content, state.app_git_describe)
        )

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

    @app.get("/download/plain/<raw_name:path>")
    def download_recording_plain(raw_name: str) -> HTTPResponse:
        resolved = resolve_recording_path(state, raw_name)
        if resolved is None:
            return text_response(HTTPStatus.NOT_FOUND, "File not found")

        safe_name, path = resolved
        return download_response(
            safe_name=plain_recording_download_name(safe_name),
            body=iter_file_chunks(path),
            content_type="application/gpx+xml; charset=utf-8",
            content_encoding="gzip",
        )

    @app.get("/download/pumpfoil/<raw_name:path>")
    def download_recording_pumpfoil(raw_name: str) -> HTTPResponse:
        resolved = resolve_recording_path(state, raw_name)
        if resolved is None:
            return text_response(HTTPStatus.NOT_FOUND, "File not found")

        safe_name, path = resolved
        try:
            body = gpx.to_pumpfoil_bytes(path.read_bytes())
        except (OSError, ValueError) as exc:
            return text_response(HTTPStatus.INTERNAL_SERVER_ERROR, f"Convert error: {exc}")

        pumpfoil_name = safe_name.removesuffix(".gz")
        return download_response(
            safe_name=pumpfoil_name,
            body=body,
            content_type="application/gpx+xml; charset=utf-8",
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


def render_error_report(file_name: str, content: str, app_git_describe: str) -> str:
    return render_template(
        "error_report.tpl",
        file_name=file_name,
        content=content,
        download_url=f"/download/error-report/{quote(file_name)}",
        app_git_describe=app_git_describe,
    )


def render_template(template_name: str, **kwargs) -> str:
    return template(
        template_name,
        template_lookup=[str(VIEWS_DIR)],
        common_style=zenburn.COMMON_STYLE,
        footer_version_label=footer_version_label(kwargs.pop("app_git_describe", None)),
        **kwargs,
    )


def footer_version_label(app_git_describe: str | None) -> str:
    value = (app_git_describe or "").strip() or "unknown"
    return f"Foil app version: {value}"


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent


def app_git_describe() -> str:
    try:
        result = subprocess.run(
            ["git", "describe", "--dirty", "--always", "--long"],
            cwd=repo_root(),
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        LOGGER.warning("Git describe failed: %s", exc)
        return "unknown"

    value = result.stdout.strip()
    if value:
        return value

    LOGGER.warning("Git describe returned empty output")
    return "unknown"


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

    def _stream_to_dest(file_like, dest_path: Path, expected_length: int | None = None) -> int:
        """Stream file_like to temp file in destination_dir, then atomically replace dest_path.

        Returns bytes written. Raises ValueError if expected_length given but not met.
        """
        with tempfile.NamedTemporaryFile(dir=destination_dir, delete=False) as tmp:
            tmp_path = Path(tmp.name)
            written = 0
            while True:
                to_read = 64 * 1024
                if expected_length is not None:
                    remaining = expected_length - written
                    if remaining <= 0:
                        break
                    to_read = min(to_read, remaining)
                chunk = file_like.read(to_read)
                if not chunk:
                    break
                tmp.write(chunk)
                written += len(chunk)
                if expected_length is not None and written >= expected_length:
                    break
        if expected_length is not None and written != expected_length:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise ValueError("Incomplete upload")
        tmp_path.replace(dest_path)
        return written

    is_multipart = content_type.startswith("multipart/form-data")

    if is_multipart:
        upload = request.files.get("file")
        if upload is None:
            return text_response(HTTPStatus.BAD_REQUEST, "No file field found")

        raw_name = getattr(upload, "raw_filename", None) or upload.filename
        safe_name = Path(raw_name or fallback_name).name or fallback_name
        if not is_valid_name(safe_name):
            return text_response(HTTPStatus.BAD_REQUEST, invalid_message)

        destination = destination_dir / safe_name
        try:
            bytes_written = _stream_to_dest(upload.file, destination, None)
        except OSError as exc:
            return text_response(HTTPStatus.INTERNAL_SERVER_ERROR, f"Read failed: {exc}")
        except ValueError as exc:
            return text_response(HTTPStatus.BAD_REQUEST, str(exc))

    else:
        # Non-multipart uploads (watch, curl without -F) send raw body.
        # Allow client to provide filename via X-Filename or X-File-Name header.
        LOGGER.info("post upload")
        content_length = None
        cl = request.environ.get("CONTENT_LENGTH")
        if cl:
            try:
                content_length = int(cl)
            except Exception:
                content_length = None

        raw_name = request.headers.get("X-Filename") or request.headers.get("X-File-Name")
        safe_name = Path(raw_name or fallback_name).name or fallback_name
        if not is_valid_name(safe_name):
            return text_response(HTTPStatus.BAD_REQUEST, invalid_message)

        destination = destination_dir / safe_name
        try:
            bytes_written = _stream_to_dest(request.body, destination, content_length)
        except OSError as exc:
            return text_response(HTTPStatus.INTERNAL_SERVER_ERROR, f"Read failed: {exc}")
        except ValueError as exc:
            return text_response(HTTPStatus.BAD_REQUEST, str(exc))

    if is_multipart:
        LOGGER.info("Uploaded %s %s (%s bytes)", upload_label, safe_name, bytes_written)
    else:
        LOGGER.info("Uploaded %s %s (%s bytes) via raw body", upload_label, safe_name, bytes_written)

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


def plain_recording_download_name(name: str) -> str:
    return name.removesuffix(".gz")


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


def recording_html_cache_is_outdated(output_path: Path, app_git_describe: str) -> bool:
    if not output_path.exists():
        return True

    try:
        with output_path.open("r", encoding="utf-8", errors="ignore") as handle:
            head = handle.read(8192)
    except OSError:
        return True

    return (
        plotting.RECORDING_HTML_VERSION_MARKER not in head
        or plotting.recording_html_git_describe_marker(app_git_describe) not in head
    )


def recording_cache_paths(source_path: Path) -> tuple[Path, ...]:
    return (default_html_output_path(source_path),)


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
    *,
    safe_name: str,
    body: bytes | Iterable[bytes],
    content_type: str,
    content_encoding: str | None = None,
) -> HTTPResponse:
    headers = {
        "Content-Type": content_type,
        "Content-Disposition": f'attachment; filename="{safe_name}"',
    }
    if content_encoding is not None:
        headers["Content-Encoding"] = content_encoding

    return HTTPResponse(
        body=body,
        status=HTTPStatus.OK.value,
        headers=headers,
    )


def iter_file_chunks(path: Path, chunk_size: int = 64 * 1024) -> Iterable[bytes]:
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                return
            yield chunk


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
        app_git_describe=app_git_describe(),
    )
    LOGGER.info("Uploads directory: %s", state.uploads_dir)
    LOGGER.info("Error reports directory: %s", state.error_reports_dir)
    LOGGER.info("Foil app version: %s", state.app_git_describe)

    app = create_app(state)
    with make_server(
        "0.0.0.0",
        args.port,
        app,
        server_class=ThreadingWSGIServer,
        handler_class=LoggingWSGIRequestHandler,
    ) as httpd:
        LOGGER.info("Foil server listening on http://0.0.0.0:%s", args.port)
        httpd.serve_forever()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
