"""Shared CLI and browser workflows for supported configuration targets."""

import json
import logging
from pathlib import Path
import re
from importlib.resources import files

from pali import getLogger

from . import archive
from .app_logging import log_failure
from .config import ConfigError, ConfigStore, revision

_LOG = getLogger(__name__)

READABLE = ("present", "symlink")
MAX_TEXT = 256 * 1024
MAX_BUNDLE = archive.MAX_BUNDLE
_SECRET = re.compile(
    r"""(?im)-----BEGIN [^-\r\n]*PRIVATE KEY-----|"""
    r"""\b[\w.-]*(?:token|password|passwd|api[_-]?key|client[_-]?secret|authorization)"""
    r"""\s*["']?\s*[:=]\s*\S"""
)


def target(store, key, *, expected_path=None):
    registry = store.registry.active()
    if not isinstance(key, str) or key not in registry:
        raise ConfigError("Unknown configuration ID; use the IDs from 'dotport list'")
    target = registry[key]
    if expected_path is not None and expected_path != str(store.root / target.path):
        raise ConfigError("Configuration registration changed; refresh and retry")
    return target


def inventory(store):
    items = [
        {"id": key, "category": item.category, "label": item.label,
         **store.details(item.path),
         "template": bool(item.template), "tool": item.tool, "syntax": item.syntax}
        for key, item in store.registry.active().items()
    ]
    _LOG.debug("Inspected %d supported configuration targets", len(items))
    return items


def inspect(store, key, *, approved=None, **options):
    item = target(store, key)
    details, data, version = store.inspect(item.path, limit=MAX_TEXT, approved=approved, **options)
    try:
        content = data.decode("utf-8") if data is not None else ""
    except UnicodeDecodeError as exc:
        raise ConfigError("Configuration is not UTF-8 text") from exc
    if "\0" in content:
        raise ConfigError("Configuration is not text")
    return {**details, "content": content, "revision": version}


def require_editable(item):
    if item["status"] == "approval-required":
        raise ConfigError(f'Explicit approval required for destination: {item["destination"]}')
    if item["status"] not in (*READABLE, "missing"):
        raise ConfigError(f'Configuration path is {item["status"]}')


def text_bytes(content):
    if not isinstance(content, str) or "\0" in content:
        raise ConfigError("Expected UTF-8 configuration text")
    try:
        data = content.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ConfigError("Expected UTF-8 configuration text") from exc
    if len(data) > MAX_TEXT:
        raise ConfigError("Configuration exceeds the 256 KiB size limit")
    return data


def save(store, key, content, expected, *, approved=None, expected_path=None):
    return save_result(store, key, content, expected, approved=approved,
                       expected_path=expected_path)["backup"]


def save_result(store, key, content, expected, *, approved=None, expected_path=None):
    item = target(store, key, expected_path=expected_path)
    saved = store.write_result(item.path, text_bytes(content), expected=expected,
                               create_parents=True, track_creation=True, approved=approved)
    if saved["backup"] is not None:
        _LOG.info("Configuration saved with recovery snapshot: %s", key)
    else:
        _LOG.debug("Configuration unchanged: %s", key)
    return {**saved, "content": content}


def template(store, key):
    name = target(store, key).template
    if not name:
        raise ConfigError("No template is available for this configuration")
    return files("dotport").joinpath("templates", name).read_text(encoding="utf-8")


_KNOWN_SECRET = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"(?:AKIA|ASIA)[A-Z0-9]{16}|sk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,})\b"
    r"|[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@",
    re.IGNORECASE,
)
_PRIVATE = re.compile(
    r"/(?:home|Users)/|\b[\w.-]+@|\b[\w.-]+\.(?:local|internal|lan)\b|"
    r"\b(?:10\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.)\d+",
    re.IGNORECASE,
)


def portable_text(content):
    data = text_bytes(content)
    if _SECRET.search(content) or _KNOWN_SECRET.search(content):
        raise ConfigError("Possible credential in configuration; remove it before transferring")
    return data


def approvals_for(approvals, keys):
    if approvals is None:
        return {}
    if not isinstance(approvals, dict) or any(
        key not in keys or not isinstance(path, str) or not Path(path).is_absolute()
        for key, path in approvals.items()
    ):
        raise ConfigError("Approvals must map selected configuration IDs to exact absolute destinations")
    return approvals


def review_export(store, keys, *, approvals=None, reviewed=None):
    if not isinstance(keys, list) or not 0 < len(keys) <= len(store.registry.active()):
        raise ConfigError("Select one or more configuration IDs explicitly")
    for key in keys:
        target(store, key)
    if len(set(keys)) != len(keys):
        raise ConfigError("Select each configuration only once")
    approvals = approvals_for(approvals, keys)
    bindings = reviewed_bindings(reviewed)
    if reviewed is not None and list(bindings) != keys:
        raise ConfigError("Export selection changed; review again")
    items = []
    for key in keys:
        try:
            options = {"expected_binding": bindings[key]} if key in bindings else {}
            current = inspect(store, key, approved=approvals.get(key), transfer=True, **options)
            require_editable(current)
            if current["status"] == "missing":
                raise ConfigError("Configuration is missing")
            portable_text(current["content"])
        except (ConfigError, OSError) as exc:
            raise ConfigError(f"{key}: {exc}") from exc
        warning = ("May contain private hosts, usernames or machine-specific paths."
                   if _PRIVATE.search(current["content"]) else None)
        items.append({"id": key, **current, "warning": warning})
    return items


def export_bundle(store, keys, *, approvals=None, reviewed=None):
    items = review_export(store, keys, approvals=approvals, reviewed=reviewed)
    if reviewed is not None and reviewed != export_revisions(items):
        raise ConfigError("Export selection or configuration changed; review again")
    _LOG.info("Preparing export bundle (%d selections)", len(items))
    return {
        "format": "dotport",
        "version": 1,
        "configurations": {
            item["id"]: {"text": item["content"], "sha256": revision(text_bytes(item["content"]))}
            for item in items
        },
    }


def export_revisions(items):
    return [{key: item[key] for key in ("id", "path", "destination", "revision", "binding")} for item in items]


def reviewed_bindings(reviewed):
    if reviewed is None:
        return {}
    if not isinstance(reviewed, list) or any(
        not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or "binding" not in entry
        for entry in reviewed
    ):
        raise ConfigError("Invalid review; preview again")
    return {entry["id"]: entry["binding"] for entry in reviewed if entry.get("action") != "blocked"}


def bundle_bytes(bundle):
    data = json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    if len(data) > MAX_BUNDLE:
        raise ConfigError("Bundle exceeds the 8 MiB limit; export fewer configurations")
    return data


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ConfigError("Duplicate property in bundle manifest")
        result[key] = value
    return result


def parse_bundle(data):
    if len(data) > MAX_BUNDLE:
        raise ConfigError("Bundle exceeds the 8 MiB limit")
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object)
    except ConfigError:
        raise
    except (ValueError, RecursionError) as exc:
        raise ConfigError("Expected a valid UTF-8 dotport.json bundle manifest") from exc


def read_bundle(path):
    path = Path(path)
    if path.is_dir():
        return parse_bundle(ConfigStore(path).read(archive.MANIFEST, limit=MAX_BUNDLE))
    return parse_bundle(archive.read(path))


def preview(store, bundle, *, approvals=None, reviewed=None):
    if (
        not isinstance(bundle, dict) or bundle.get("format") != "dotport"
        or type(bundle.get("version")) is not int or bundle["version"] != 1
        or not isinstance(bundle.get("configurations"), dict) or not bundle["configurations"]
    ):
        raise ConfigError("Expected a nonempty DotPort version 1 bundle")
    configurations = bundle["configurations"]
    approvals = approvals_for(approvals, configurations)
    bindings = reviewed_bindings(reviewed)
    plan = []
    for key, entry in configurations.items():
        path = target(store, key).path
        if not isinstance(entry, dict):
            raise ConfigError(f"Invalid bundle entry: {key}")
        try:
            incoming = revision(portable_text(entry.get("text")))
        except ConfigError as exc:
            raise ConfigError(f"{key}: {exc}") from exc
        if incoming != entry.get("sha256"):
            raise ConfigError(f"Bundle checksum does not match: {key}")
        approved = approvals.get(key)
        details = {"path": str(store.root / path), "status": "unreadable", "destination": None}
        binding = None
        try:
            details = store.details(path)
            options = {"expected_binding": bindings[key]} if key in bindings else {}
            current = inspect(store, key, approved=approved, transfer=True, **options)
            binding = current["binding"]
            details = {field: current[field] for field in details}
            require_editable(current)
        except (ConfigError, OSError) as exc:
            action, version, reason = "blocked", None, str(exc)
        else:
            action = ("create" if current["status"] == "missing" else
                      "unchanged" if current["content"] == entry["text"] else "replace")
            version, reason = current["revision"], None
        plan.append({"id": key, **details, "action": action, "revision": version,
                     "approved_destination": approved, "reason": reason, "sha256": incoming,
                     "binding": binding})
    _LOG.debug("Evaluated import plan (%d selections)", len(plan))
    return plan


def apply(store, bundle, reviewed, *, selected=None, approvals=None):
    plan = preview(store, bundle, approvals=approvals, reviewed=reviewed)
    if plan != reviewed:
        raise ConfigError("Import plan changed; preview again before applying")
    if selected is not None:
        if (not isinstance(selected, list) or not selected or
                any(not isinstance(key, str) or key not in bundle["configurations"] for key in selected)
                or len(set(selected)) != len(selected)):
            raise ConfigError("Select one or more distinct IDs from the import preview")
        plan = [item for item in plan if item["id"] in selected]
    if any(item["action"] == "blocked" for item in plan):
        raise ConfigError("Import selection has blocked targets; resolve or deselect them before applying")
    results = []
    for item in plan:
        key = item["id"]
        try:
            backup = None
            if item["action"] != "unchanged":
                backup = save(store, key, bundle["configurations"][key]["text"], item["revision"],
                              approved=item["approved_destination"], expected_path=item["path"])
        except (ConfigError, OSError) as exc:
            log_failure(_LOG, logging.WARNING, "Import save", exc)
            results.append({"id": key, "action": "failed", "backup": getattr(exc, "backup", None),
                            "error": str(exc)})
        else:
            results.append({"id": key, "action": item["action"], "backup": backup})
    failed = sum(item["action"] == "failed" for item in results)
    _LOG.info("Import apply finished (%d selections, %d failed)", len(results), failed)
    return results
