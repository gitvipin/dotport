"""Loopback-only HTTP interface to the same workflows as the CLI."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
import json
import secrets
from urllib.parse import urlsplit
import webbrowser

from .config import ConfigError
from .version import __version__
from . import workflows as flow

_ASSETS = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}


class _Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def log_message(self, *args):
        # Never log request paths, config content, or backup IDs.
        pass

    def _send(self, status, data, content_type="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status, payload):
        self._send(status, json.dumps(payload).encode("utf-8"))

    def _local(self, write=False):
        hosts = self.headers.get_all("Host", [])
        origins = self.headers.get_all("Origin", [])
        return hosts == [self.server.authority] and (
            origins == [self.server.origin] if write or origins else True
        )

    def do_GET(self):
        if not self._local():
            self._json(403, {"error": "Use the exact loopback URL printed by DotPort"})
            return
        try:
            route = urlsplit(self.path).path
            if route in _ASSETS:
                resource, media = _ASSETS[route]
                self._send(200, files("dotport").joinpath("static", resource).read_bytes(), media)
            elif route == "/api/status":
                self._json(200, {"root": str(self.server.store.root), "version": __version__,
                                 "targets": flow.inventory(self.server.store), "csrf": self.server.token})
            elif route == "/api/backups":
                supported = {item.path for item in flow.CATALOG.values()}
                backups = [item for item in self.server.store.backups()
                           if item["target"] is None or item["target"] in supported]
                self._json(200, {"backups": backups})
            elif route.startswith("/api/config/"):
                self._json(200, flow.inspect(self.server.store, route.removeprefix("/api/config/")))
            else:
                self._json(404, {"error": "Unknown endpoint"})
        except FileNotFoundError:
            self._json(404, {"error": "File no longer exists; refresh and try again"})
        except (ValueError, OSError) as exc:
            self._json(400, {"error": str(exc)})

    def do_POST(self):
        token = self.headers.get("X-DotPort-CSRF", "")
        if not self._local(write=True) or not secrets.compare_digest(token.encode(), self.server.token.encode()):
            self._json(403, {"error": "Local origin and valid session token required"})
            return
        if self.headers.get_content_type() != "application/json" or self.headers.get("Transfer-Encoding"):
            self._json(415, {"error": "Expected a JSON request"})
            return
        try:
            lengths = self.headers.get_all("Content-Length", [])
            if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdecimal():
                raise ConfigError("Expected a request length")
            length = int(lengths[0])
            if not 0 < length <= flow.MAX_BUNDLE + 65536:
                self._json(413, {"error": "Request exceeds the allowed size"})
                return
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ConfigError("Expected a JSON object")
            result = self._action(urlsplit(self.path).path, data)
            if result is None:
                self._json(404, {"error": "Unknown endpoint"})
            else:
                self._json(200, result)
        except (KeyError, TypeError, ValueError, RecursionError, OSError) as exc:
            self._json(400, {"error": str(exc) if isinstance(exc, (ConfigError, OSError)) else "Invalid request data"})

    def _action(self, route, data):
        store = self.server.store
        if route == "/api/export":
            bundle = flow.export_bundle(store, data["ids"])
            flow.bundle_bytes(bundle)  # Enforce the same transfer limit as the CLI.
            return bundle
        if route == "/api/import/preview":
            return {"plan": flow.preview(store, data["bundle"])}
        if route == "/api/import/apply":
            return {"results": flow.apply(store, data["bundle"], data["plan"])}
        if route not in ("/api/open", "/api/save", "/api/template", "/api/backup", "/api/restore"):
            return None
        key = data["id"]
        path = flow.target(key).path
        approved = data.get("approved_destination")
        if approved is not None and not isinstance(approved, str):
            raise ConfigError("Expected the exact approved destination")
        if route == "/api/open":
            return flow.inspect(store, key, approved=approved)
        if route == "/api/backup":
            options = {"expected": data["revision"]} if "revision" in data else {}
            return {"backup": store.backup(path, approved=approved, **options)}
        if route == "/api/restore":
            return {"backup": store.restore(path, data["backup"], approved=approved)}
        content = flow.template(key) if route == "/api/template" else data["content"]
        return flow.save_result(store, key, content, data["revision"], approved=approved)


class DotPortServer(ThreadingHTTPServer):
    def __init__(self, store, port=8765):
        super().__init__(("127.0.0.1", port), _Handler)
        self.store = store
        self.authority = f"127.0.0.1:{self.server_address[1]}"
        self.origin = f"http://{self.authority}"
        self.token = secrets.token_urlsafe(32)


def serve(store, port, open_browser=False):
    with DotPortServer(store, port) as server:
        print(f"DotPort is running at {server.origin} (Ctrl+C to stop)", flush=True)
        if open_browser:
            webbrowser.open(server.origin)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
