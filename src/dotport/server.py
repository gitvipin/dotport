"""Loopback-only HTTP interface to the same workflows as the CLI."""

import base64
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
import json
import logging
import secrets
import sys
from urllib.parse import urlsplit
import webbrowser

from pali import getLogger

from .app_config import _MAX_BACKUP_COUNT, editable_preferences, load_app_config, update_app_preferences
from .app_logging import LOG_LEVELS, log_failure
from .config import ConfigError
from .discovery import discover_candidates
from .version import __version__
from . import archive, workflows as flow

_LOG = getLogger(__name__)

# Map existing inventory groups to browser labels without changing the CLI
# catalog or re-declaring which files belong to each tool.
_BROWSER_GROUPS = {
    "Aliases": ("Shell", "Aliases"),
    "Shell": ("Shell", "Bash"),
    "Git": ("Development tools", "Git"),
    "Vim": ("Development tools", "Vim"),
    "Screen": ("Development tools", "Screen"),
    "VS Code": ("Editors", "VS Code"),
    "Codex": ("AI tools", "Codex"),
    "Claude": ("AI tools", "Claude Code"),
}

_ASSETS = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/editor.js": ("editor.js", "text/javascript"),
    "/codemirror.js": ("codemirror.js", "text/javascript"),
    "/app.js": ("app.js", "text/javascript"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
}


def _catalog_item(key, target, **details):
    category, tool = _BROWSER_GROUPS.get(target.category, (target.category, None))
    return {"id": key, "label": target.label, "category": target.category,
            "browser_category": category if tool == target.tool else target.category,
            "tool": target.tool or "Custom", "syntax": target.syntax,
            "relative_path": target.path, "template": bool(target.template), **details}


def _catalog(store):
    registrations = store.registry.registrations()
    observations = discover_candidates(store, registrations=registrations)
    by_path = {candidate.target.path: candidate for candidate in observations}
    registered_paths = {entry.target.path for entry in registrations.values()}
    items = []
    for key, entry in registrations.items():
        path = entry.target.path
        observation = by_path.get(path)
        try:
            details = store.details(path) if entry.enabled else {
                "path": str(store.root / path), "destination": None,
                "status": observation.status if observation else "unsupported",
            }
        except OSError:
            details = {"path": str(store.root / path), "destination": None, "status": "unreadable"}
        if observation and observation.status == "unreadable" and details["status"] != "approval-required":
            details["status"] = "unreadable"
        items.append(_catalog_item(key, entry.target, enabled=entry.enabled, **details))
    candidates = [
        _catalog_item(candidate.id, candidate.target, status=candidate.status)
        for candidate in observations if candidate.target.path not in registered_paths
    ]
    return {"targets": [item for item in items if item["enabled"]],
            "registrations": items, "candidates": candidates}


def _registration_action(store, action, data):
    key = data.get("id")
    metadata = {field: data[field] for field in ("name", "category", "syntax") if field in data}
    if action == "add":
        key, entry = store.registry.add_path(data["path"], key=key, **metadata)
    elif action == "manage":
        registrations = store.registry.registrations()
        # Discovery can report a known path under its catalog ID even when
        # registered under a different ID. The effective ID is authoritative.
        candidates = {item.target.path: item for item in
                      discover_candidates(store, registrations=registrations)}
        candidate = candidates.get(data["path"])
        expected_id = next((registered_id for registered_id, item in registrations.items()
                            if item.target.path == data["path"]), candidate.id if candidate else None)
        if not candidate or key != expected_id or candidate.status not in flow.READABLE:
            raise ConfigError("Configuration is no longer available to manage; refresh and retry")
        if key != candidate.id:
            candidate = replace(candidate, id=key)
        entry = store.registry.register(candidate, reenable=True, **metadata)
    elif action == "update":
        entry = store.registry.update(key, **metadata)
    elif action == "enabled":
        entry = store.registry.set_enabled(key, data["enabled"])
    else:
        return None
    return _catalog_item(key, entry.target, enabled=entry.enabled)


class _Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def log_message(self, *args):
        # Never log request paths, config content, or backup IDs.
        pass

    def _send(self, status, data, content_type="application/json", *, style_nonce=None):
        self.send_response(status)
        if content_type == "application/zip":
            self.send_header("Content-Disposition", 'attachment; filename="dotport-environment.zip"')
        else:
            content_type += "; charset=utf-8"
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        policy = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'none'"
        if style_nonce:
            policy += f"; style-src 'self' 'nonce-{style_nonce}'"
        self.send_header("Content-Security-Policy", policy)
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

    def _settings(self, preferences):
        server = self.server
        running = server.config
        state = server.store.config_root / ".dotport"
        return {
            "preferences": editable_preferences(preferences),
            "warning": preferences.warning,
            "root": str(server.store.root),
            "version": __version__,
            "config_path": str(state / "config.ini"),
            "log_path": str(state / "dotport.log"),
            "log_levels": LOG_LEVELS,
            "max_backup_count": _MAX_BACKUP_COUNT,
            "log_level": server.log_level,
            "file_logging": running.file_logging,
            "persistent_logging": (
                "Not configured by this server" if server.logging_status is None
                else server.logging_status.console_reason
            ),
            "max_bytes": running.max_bytes,
            "backup_count": running.backup_count,
            "log_level_override": server.log_level_override,
            "logging_restart_required": any(
                getattr(preferences, key) != getattr(running, key)
                for key in ("log_level", "file_logging", "max_bytes", "backup_count")
            ),
        }

    def do_GET(self):
        if not self._local():
            _LOG.warning("Rejected HTTP read: invalid local host or origin")
            self._json(403, {"error": "Use the exact loopback URL printed by DotPort"})
            return
        try:
            route = urlsplit(self.path).path
            if route in _ASSETS:
                resource, media = _ASSETS[route]
                data = files("dotport").joinpath("static", resource).read_bytes()
                style_nonce = None
                if route == "/":
                    appearance = load_app_config(self.server.store.config_root)
                    data = data.replace(b"{{theme}}", appearance.theme.encode("ascii"))
                    data = data.replace(b"{{editor_theme}}", appearance.editor_theme.encode("ascii"))
                    data = data.replace(b"{{version}}", __version__.encode("ascii"))
                    data = data.replace(b"{{editor_engine}}", appearance.editor_engine.encode("ascii"))
                    highlighting = b"true" if appearance.syntax_highlighting else b"false"
                    data = data.replace(b"{{syntax_highlighting}}", highlighting)
                    # CodeMirror mounts its own stylesheet. Allow only this page's
                    # style modules, without permitting arbitrary inline styles.
                    if appearance.editor_engine == "codemirror":
                        style_nonce = secrets.token_urlsafe(24)
                    data = data.replace(b"{{editor_style_nonce}}", (style_nonce or "").encode("ascii"))
                self._send(200, data, media, style_nonce=style_nonce)
            elif route == "/api/status":
                store = self.server.store
                self._json(200, {"root": str(store.root), "version": __version__,
                                 **_catalog(store), "csrf": self.server.token})
            elif route == "/api/settings":
                self._json(200, self._settings(load_app_config(self.server.store.config_root)))
            elif route == "/api/backups":
                self._json(200, {"backups": flow.backup_inventory(self.server.store)})
            elif route.startswith("/api/config/"):
                self._json(200, flow.inspect(self.server.store, route.removeprefix("/api/config/")))
            else:
                self._json(404, {"error": "Unknown endpoint"})
        except FileNotFoundError as exc:
            log_failure(_LOG, logging.DEBUG, "HTTP read", exc)
            self._json(404, {"error": "File no longer exists; refresh and try again"})
        except (ValueError, OSError) as exc:
            log_failure(_LOG, logging.WARNING, "HTTP read", exc)
            self._json(400, {"error": str(exc)})

    def do_POST(self):
        token = self.headers.get("X-DotPort-CSRF", "")
        if not self._local(write=True) or not secrets.compare_digest(token.encode(), self.server.token.encode()):
            _LOG.warning("Rejected HTTP write: invalid local origin or session token")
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
            route = urlsplit(self.path).path
            limit = flow.MAX_BUNDLE + 65536
            if route == "/api/settings":
                limit = 16 * 1024
            elif route in ("/api/import/preview", "/api/import/apply", "/api/import/register"):
                limit = 4 * ((archive.MAX_ARCHIVE + 2) // 3) + 256 * 1024
            if not 0 < length <= limit:
                self._json(413, {"error": "Request exceeds the allowed size"})
                return
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ConfigError("Expected a JSON object")
            result = self._action(route, data)
            if result is None:
                self._json(404, {"error": "Unknown endpoint"})
            elif route == "/api/export/zip":
                self._send(200, result, "application/zip")
                _LOG.info("Export response sent (ZIP)")
            else:
                self._json(200, result)
                if route == "/api/export":
                    _LOG.info("Export response sent (JSON)")
        except (KeyError, TypeError, ValueError, RecursionError, OSError) as exc:
            log_failure(_LOG, logging.WARNING, "HTTP write", exc)
            self._json(400, {"error": str(exc) if isinstance(exc, (ConfigError, OSError)) else "Invalid request data"})

    def _action(self, route, data):
        store = self.server.store
        if route == "/api/settings":
            if set(data) != {"changes", "expected"}:
                raise ConfigError("Submit settings changes and their previously read values.")
            return self._settings(update_app_preferences(store.config_root, data["changes"], data["expected"]))
        if route.startswith("/api/registry/"):
            return _registration_action(store, route.removeprefix("/api/registry/"), data)
        if route == "/api/export/review":
            items = flow.review_export(store, data["ids"], approvals=data.get("approvals"))
            return {"items": items, "review": flow.export_revisions(items)}
        if route in ("/api/export", "/api/export/zip"):
            review = data.get("review")
            options = {"approvals": data.get("approvals"), "reviewed": review}
            if route == "/api/export/zip" and not isinstance(review, list):
                raise ConfigError("Review the export selection before downloading")
            if route.endswith("/zip"):
                return flow.export_zip(store, data["ids"], **options)
            bundle = flow.export_bundle(store, data["ids"], **options)
            flow.bundle_bytes(bundle)  # Enforce the legacy manifest size limit.
            return bundle
        if route in ("/api/import/preview", "/api/import/apply", "/api/import/register"):
            if "upload" in data:
                try:
                    uploaded = base64.b64decode(data["upload"], validate=True)
                except (TypeError, ValueError) as exc:
                    raise ConfigError("Invalid archive upload") from exc
                if data.get("kind") == "zip":
                    uploaded = archive.unpack(uploaded)
                elif data.get("kind") != "json":
                    raise ConfigError("Select a .zip archive or dotport.json manifest")
                bundle = flow.decode_bundle(uploaded)
            else:
                bundle = data["bundle"]  # Legacy JSON clients.
                flow.require_legacy_bundle(bundle)
            approvals = data.get("approvals")
            if route.endswith("/preview"):
                return {"plan": flow.preview(store, bundle, approvals=approvals)}
            if route.endswith("/register"):
                flow.register_import(store, bundle, data["id"], proposal=data.get("proposal"),
                                     enable_path=data.get("enable_path"), approvals=approvals)
                return {"registered": data["id"]}
            return {"results": flow.apply(store, bundle, data["plan"], selected=data.get("selected"),
                                          approvals=approvals)}
        if route not in ("/api/open", "/api/save", "/api/template", "/api/backup",
                         "/api/restore", "/api/restore/preview"):
            return None
        key = data["id"]
        expected_path = data.get("expected_path")
        approved = data.get("approved_destination")
        if approved is not None and not isinstance(approved, str):
            raise ConfigError("Expected the exact approved destination")
        if route == "/api/restore/preview":
            return flow.preview_restore(store, key, data["backup"], approved=approved,
                                        expected_path=expected_path)
        path = flow.target(store, key, expected_path=expected_path).path
        if route == "/api/open":
            return flow.inspect(store, key, approved=approved)
        if route == "/api/backup":
            options = {"expected": data["revision"]} if "revision" in data else {}
            return {"backup": store.backup(path, approved=approved, **options)}
        if route == "/api/restore":
            options = {"reviewed": data["revision"]} if "revision" in data else {}
            return {"backup": store.restore(path, data["backup"], approved=approved, **options)}
        content = flow.template(store, key) if route == "/api/template" else data["content"]
        return flow.save_result(store, key, content, data["revision"], approved=approved,
                                expected_path=expected_path, reason="template" if route == "/api/template" else "edit")


class DotPortServer(ThreadingHTTPServer):
    def __init__(self, store, port=8765, *, config=None, log_level=None, logging_status=None):
        self.logging_status = logging_status
        self.config = config if config is not None else load_app_config(store.config_root)
        self.log_level = log_level if log_level is not None else self.config.log_level
        self.log_level_override = log_level is not None
        super().__init__(("127.0.0.1", port), _Handler)
        self.store = store
        self.authority = f"127.0.0.1:{self.server_address[1]}"
        self.origin = f"http://{self.authority}"
        self.token = secrets.token_urlsafe(32)

    def handle_error(self, request, client_address):
        log_failure(_LOG, logging.ERROR, "HTTP request", sys.exc_info()[1])


def serve(store, port, open_browser=False, *, config=None, log_level=None, logging_status=None):
    with DotPortServer(store, port, config=config, log_level=log_level,
                       logging_status=logging_status) as server:
        _LOG.info("Loopback HTTP server listening on port %d", server.server_address[1])
        print(f"DotPort is running at {server.origin} (Ctrl+C to stop)", flush=True)
        try:
            if open_browser:
                webbrowser.open(server.origin)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
        finally:
            _LOG.info("Loopback HTTP server stopped")
