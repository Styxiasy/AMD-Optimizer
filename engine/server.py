"""Local HTTP server for the PulseTune dashboard and its JSON API."""
from __future__ import annotations

import json
import mimetypes
import re
import sys
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from .manager import ConflictError, GameLaunchError, NotFoundError
from .providers import ProviderError

MAX_BODY = 2_000_000
MIME_OVERRIDES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}

GAME_RE = re.compile(r"^/api/games/([^/]+)$")
GAME_LAUNCH_RE = re.compile(r"^/api/games/([^/]+)/launch$")
PROFILE_RE = re.compile(r"^/api/profiles/([^/]+)$")


class PulseServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, manager, web_dir):
        super().__init__(address, PulseHandler)
        self.manager = manager
        self.web_dir = Path(web_dir).resolve()


class PulseHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "PulseTune/1.2"

    # Keep the console clean while serving a single-page app.
    def log_message(self, fmt, *args):
        return

    # ------------------------------------------------------------- responding
    def _send_bytes(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _send_error_json(self, status, message):
        self._send_json(status, {"ok": False, "error": str(message)})

    def _send_ok(self, data):
        self._send_json(HTTPStatus.OK, {"ok": True, "data": data})

    def _read_json(self):
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type != "application/json":
            raise ValueError("Requests must use Content-Type: application/json.")
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            raise ValueError("Invalid Content-Length.") from None
        if length < 0 or length > MAX_BODY:
            raise ValueError("Request body is too large.")
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ValueError("Invalid JSON body.") from None
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object.")
        return data

    # ------------------------------------------------------------------ routes
    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        if path == "/api/status":
            self._send_json(HTTPStatus.OK, self.server.manager.status())
            return
        if path == "/api/health":
            self._send_json(
                HTTPStatus.OK,
                {"ok": True, "mode": self.server.manager.mode, "version": "1.2.0"},
            )
            return
        self._serve_static(path)

    def do_POST(self):
        path = unquote(urlparse(self.path).path)
        manager = self.server.manager
        try:
            data = self._read_json()
            if path == "/api/profiles":
                self._send_ok(manager.create_profile(data))
            elif path == "/api/profiles/apply":
                self._send_ok(manager.apply_profile(data.get("id")))
            elif path == "/api/profiles/apply":
                self._send_ok(manager.apply_profile(data.get("id")))
            elif path == "/api/profiles/reset":
                self._send_ok(manager.reset_stock())
            elif path == "/api/games":
                self._send_ok(manager.add_game(data))
            elif path == "/api/games/scan/steam":
                self._send_ok(manager.scan_steam_games())
            elif path == "/api/safety":
                self._send_ok(manager.update_safety(data))
            elif path == "/api/tune/start":
                self._send_ok(manager.start_auto_tune(data))
            elif path == "/api/tune/cancel":
                self._send_ok(manager.cancel_auto_tune())
            elif path == "/api/smoke-test":
                self._send_ok(manager.run_smoke_test())
            elif path == "/api/benchmark/start":
                self._send_ok(manager.start_benchmark(data))
            elif path == "/api/benchmark/feed":
                self._send_ok(manager.record_feed(data.get("session_id"), data.get("fps")))
            elif path == "/api/benchmark/finish":
                self._send_ok(manager.finish_benchmark(data))
            elif path == "/api/benchmark/cancel":
                self._send_ok(manager.cancel_benchmark(data.get("session_id")))
            else:
                match = GAME_LAUNCH_RE.match(path)
                if match:
                    self._send_ok(manager.launch_game(match.group(1)))
                else:
                    self._send_error_json(HTTPStatus.NOT_FOUND, "Unknown API endpoint.")
        except Exception as exc:
            self._handle_exception(exc)

    def do_PATCH(self):
        path = unquote(urlparse(self.path).path)
        manager = self.server.manager
        try:
            data = self._read_json()
            match = GAME_RE.match(path)
            if match:
                self._send_ok(manager.update_game(match.group(1), data))
            else:
                self._send_error_json(HTTPStatus.NOT_FOUND, "Unknown API endpoint.")
        except Exception as exc:
            self._handle_exception(exc)

    def do_DELETE(self):
        path = unquote(urlparse(self.path).path)
        manager = self.server.manager
        try:
            # DELETE has no body, but require a JSON content type so a random
            # cross-site form cannot trigger it.
            content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if content_type and content_type != "application/json":
                raise ValueError("Requests must use Content-Type: application/json.")
            match = GAME_RE.match(path)
            if match:
                self._send_ok(manager.delete_game(match.group(1)))
                return
            match = PROFILE_RE.match(path)
            if match:
                self._send_ok(manager.delete_profile(match.group(1)))
                return
            self._send_error_json(HTTPStatus.NOT_FOUND, "Unknown API endpoint.")
        except Exception as exc:
            self._handle_exception(exc)

    def do_PATCH(self):
        path = unquote(urlparse(self.path).path)
        manager = self.server.manager
        try:
            data = self._read_json()
            match = GAME_RE.match(path)
            if match:
                self._send_ok(manager.update_game(match.group(1), data))
            else:
                self._send_error_json(HTTPStatus.NOT_FOUND, "Unknown API endpoint.")
        except Exception as exc:
            self._handle_exception(exc)

    def _handle_exception(self, exc):
        if isinstance(exc, ValueError):
            self._send_error_json(HTTPStatus.BAD_REQUEST, exc)
        elif isinstance(exc, NotFoundError):
            self._send_error_json(HTTPStatus.NOT_FOUND, exc)
        elif isinstance(exc, ConflictError):
            self._send_error_json(HTTPStatus.CONFLICT, exc)
        elif isinstance(exc, GameLaunchError):
            self._send_error_json(HTTPStatus.BAD_REQUEST, exc)
        elif isinstance(exc, ProviderError):
            self._send_error_json(HTTPStatus.SERVICE_UNAVAILABLE, exc)
        else:
            traceback.print_exc(file=sys.stderr)
            self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, f"Internal error: {exc}")

    # ------------------------------------------------------------------ static
    def _serve_static(self, path):
        web_dir = self.server.web_dir
        rel = path.lstrip("/") or "index.html"
        try:
            target = (web_dir / rel).resolve()
            target.relative_to(web_dir)
        except Exception:
            self._send_error_json(HTTPStatus.FORBIDDEN, "Forbidden path.")
            return
        if not target.is_file():
            self._send_error_json(HTTPStatus.NOT_FOUND, "File not found.")
            return
        try:
            body = target.read_bytes()
        except OSError:
            self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, "Could not read file.")
            return
        if not target.is_file():
            self._send_error_json(HTTPStatus.NOT_FOUND, "File not found.")
            return
        try:
            body = target.read_bytes()
        except OSError:
            self._send_error_json(HTTPStatus.INTERNAL_SERVER_ERROR, "Could not read file.")
            return
        suffix = target.suffix.lower()
        content_type = MIME_OVERRIDES.get(suffix) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        self._send_bytes(HTTPStatus.OK, body, content_type)


def make_server(host, port, manager, web_dir):
    return PulseServer((host, int(port)), manager, web_dir)
