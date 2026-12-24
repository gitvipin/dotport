"""Shared CLI and browser workflows for supported configuration targets."""

import json
import logging
from pathlib import Path
import re
from importlib.resources import files

from pali import getLogger

from . import archive
from .app_logging import log_failure
from .catalog import Target, known_targets
from .config import ConfigError, ConfigStore, revision
from .registry import _metadata, _validate_id

_LOG = getLogger(__name__)

READABLE = ("present", "symlink")
MAX_TEXT = archive.MAX_TEXT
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


def backup_inventory(store, key=None):
    """Group records by original path, with newest versions and groups first."""
    registrations = store.registry.registrations()
    if key is not None and key not in registrations:
        raise ConfigError("Unknown registration ID; use dotport files list")
    by_path = {entry.target.path: (id_, entry) for id_, entry in registrations.items()}
    groups = {}
    for record in store.backups():
        path = record["target"]
        id_, registration = by_path.get(path, (None, None))
        if key is not None and id_ != key:
            continue
        label = registration.target.label if registration else path or "Unreadable backup"
        category = registration.target.category if registration else None
        status = ("enabled" if registration.enabled else "disabled") if registration else "unregistered"
        groups.setdefault(path, []).append({
            **record, "registration": id_, "label": label, "category": category, "registration_status": status,
            "path": str(store.root / path) if path is not None else None,
        })
    return [record for group in groups.values() for record in group]


def preview_restore(store, key, backup_id, *, approved=None, expected_path=None):
    registration = store.registry.registrations().get(key)
    if registration is None or (expected_path is not None
                                and expected_path != str(store.root / registration.target.path)):
        raise ConfigError("Configuration registration changed; refresh and retry")
    details, data = store.preview_backup(registration.target.path, backup_id, approved=approved,
                                         inspect_destination=registration.enabled)
    if not registration.enabled:
        details["error"] = "Re-enable this configuration before restoring."
    if data is None:
        return {**details, "content": None, "encoding": None, "size": None, "truncated": False}
    excerpt = data[:MAX_TEXT]
    text = excerpt.decode("utf-8", errors="surrogateescape")
    binary = any((ord(char) < 32 and char not in "\t\n\r") or 0xDC80 <= ord(char) <= 0xDCFF
                 for char in text)
    return {**details, "content": excerpt.hex(" ") if binary else text,
            "encoding": "hex" if binary else "utf-8", "size": len(data), "truncated": len(data) > len(excerpt)}


def inspect(store, key, *, approved=None, expected_path=None, **options):
    item = target(store, key, expected_path=expected_path)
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


def save(store, key, content, expected, *, approved=None, expected_path=None, reason="edit"):
    return save_result(store, key, content, expected, approved=approved,
                       expected_path=expected_path, reason=reason)["backup"]


def save_result(store, key, content, expected, *, approved=None, expected_path=None, reason="edit"):
    item = target(store, key, expected_path=expected_path)
    saved = store.write_result(item.path, text_bytes(content), expected=expected,
                               create_parents=True, track_creation=True, approved=approved, reason=reason)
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
    registrations = store.registry.active()
    if not isinstance(keys, list) or not 0 < len(keys) <= len(registrations):
        raise ConfigError("Select one or more configuration IDs explicitly")
    for key in keys:
        if not isinstance(key, str) or key not in registrations:
            raise ConfigError("Unknown configuration ID; use the IDs from 'dotport list'")
    if len(set(keys)) != len(keys):
        raise ConfigError("Select each configuration only once")
    approvals = approvals_for(approvals, keys)
    bindings = reviewed_bindings(reviewed)
    if reviewed is not None and list(bindings) != keys:
        raise ConfigError("Export selection changed; review again")
    items = []
    for key in keys:
        registration = registrations[key]
        try:
            options = {"expected_binding": bindings[key]} if key in bindings else {}
            current = inspect(store, key, approved=approvals.get(key), transfer=True,
                              expected_path=str(store.root / registration.path), **options)
            require_editable(current)
            if current["status"] == "missing":
                raise ConfigError("Configuration is missing")
            portable_text(current["content"])
        except (ConfigError, OSError) as exc:
            raise ConfigError(f"{key}: {exc}") from exc
        warning = ("May contain private hosts, usernames or machine-specific paths."
                   if _PRIVATE.search(current["content"]) else None)
        items.append({"id": key, **current, "warning": warning, "registration": {
            "path": registration.path, "name": registration.label,
            "category": registration.category, "syntax": registration.syntax,
        }})
    return items


def _reviewed_export(store, keys, approvals, reviewed):
    items = review_export(store, keys, approvals=approvals, reviewed=reviewed)
    if reviewed is not None and reviewed != export_revisions(items):
        raise ConfigError("Export selection or configuration changed; review again")
    _LOG.info("Preparing export bundle (%d selections)", len(items))
    return items


def export_bundle(store, keys, *, approvals=None, reviewed=None):
    items = _reviewed_export(store, keys, approvals, reviewed)
    return {
        "format": "dotport",
        "version": 1,
        "configurations": {
            item["id"]: {"text": item["content"], "sha256": revision(text_bytes(item["content"]))}
            for item in items
        },
    }


def export_zip(store, keys, *, approvals=None, reviewed=None):
    items = _reviewed_export(store, keys, approvals, reviewed)
    configurations, payloads = {}, {}
    for item in items:
        # Strict UTF-8 decoding/encoding is lossless and does not normalize newlines.
        data = text_bytes(item["content"])
        metadata = item["registration"]
        if metadata["path"] in payloads:
            raise ConfigError("Duplicate configuration path in export")
        configurations[item["id"]] = {**metadata, "size": len(data), "sha256": revision(data)}
        payloads[metadata["path"]] = data
    return archive.pack(bundle_bytes({
        "format": "dotport", "version": 2, "configurations": configurations,
    }), payloads)


def export_revisions(items):
    return [{key: item[key] for key in ("id", "path", "destination", "revision", "binding", "registration")}
            for item in items]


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
        raise ConfigError("Expected a valid UTF-8 DotPort manifest") from exc


def _configurations(bundle, version):
    if (
        not isinstance(bundle, dict) or bundle.get("format") != "dotport"
        or type(bundle.get("version")) is not int or bundle["version"] != version
        or not isinstance(bundle.get("configurations"), dict) or not bundle["configurations"]
    ):
        raise ConfigError(f"Expected a nonempty DotPort version {version} bundle")
    return bundle["configurations"]


def require_legacy_bundle(bundle):
    _configurations(bundle, 1)
    return bundle


def decode_bundle(unpacked):
    if isinstance(unpacked, bytes):
        return require_legacy_bundle(parse_bundle(unpacked))
    manifest, payloads = unpacked
    bundle = parse_bundle(manifest)
    configurations = _configurations(bundle, 2)
    if set(bundle) != {"format", "version", "configurations"}:
        raise ConfigError("Unexpected fields in archive manifest")
    remaining = payloads.copy()
    for key, entry in configurations.items():
        _validate_id(key)
        if not isinstance(entry, dict) or set(entry) != {"path", "name", "category", "syntax", "size", "sha256"}:
            raise ConfigError(f"Invalid archive manifest entry: {key}")
        path = archive.portable_file_path(entry["path"])
        if not all(isinstance(entry[field], str) for field in ("name", "category", "syntax")):
            raise ConfigError(f"Invalid archive registration metadata: {key}")
        _metadata(Target("Custom", key, path), name=entry["name"],
                  category=entry["category"], syntax=entry["syntax"])
        data = remaining.pop(path, None)
        if data is None or type(entry["size"]) is not int or entry["size"] != len(data):
            raise ConfigError(f"Archive file missing, duplicated or has the wrong size: {key}")
        if revision(data) != entry["sha256"]:
            raise ConfigError(f"Bundle checksum does not match: {key}")
        try:
            entry["text"] = data.decode("utf-8")
            # JSON escape sequences can otherwise carry unpaired surrogates into the UI.
            entry["name"].encode("utf-8")
            entry["category"].encode("utf-8")
        except UnicodeError as exc:
            raise ConfigError(f"Archive file or registration metadata is not UTF-8: {key}") from exc
    if remaining:
        raise ConfigError("ZIP contains files not listed in the manifest")
    return bundle


def read_bundle(path):
    path = Path(path)
    if path.is_dir():
        return decode_bundle(ConfigStore(path).read(archive.MANIFEST, limit=MAX_BUNDLE))
    return decode_bundle(archive.read(path))


def preview(store, bundle, *, approvals=None, reviewed=None):
    version = 2 if isinstance(bundle, dict) and bundle.get("version") == 2 else 1
    configurations = _configurations(bundle, version)
    approvals = approvals_for(approvals, configurations)
    bindings = reviewed_bindings(reviewed)
    registrations = store.registry.registrations()
    plan = []
    for key, entry in configurations.items():
        _validate_id(key)
        if not isinstance(entry, dict):
            raise ConfigError(f"Invalid bundle entry: {key}")
        try:
            data = portable_text(entry.get("text"))
            incoming = revision(data)
        except ConfigError as exc:
            raise ConfigError(f"{key}: {exc}") from exc
        if incoming != entry.get("sha256"):
            raise ConfigError(f"Bundle checksum does not match: {key}")
        if version == 2 and (type(entry.get("size")) is not int or len(data) != entry["size"]):
            raise ConfigError(f"Invalid version 2 file size: {key}")
        registration = registrations.get(key)
        if registration is None or not registration.enabled:
            proposed = registration.target if registration else known_targets().get(key)
            suggestion = (
                {field: entry[field] for field in ("path", "name", "category", "syntax")}
                if version == 2 and registration is None else
                {"path": proposed.path, "name": proposed.label, "category": proposed.category,
                 "syntax": proposed.syntax} if proposed else
                {"path": "", "name": key, "category": "Custom", "syntax": "text"}
            )
            disabled = registration is not None
            plan.append({
                "id": key, "path": suggestion["path"], "status": "disabled" if disabled else "unregistered",
                "destination": None, "action": "registration-required", "revision": None,
                "approved_destination": None, "reason": (
                    "Re-enable the local registration to import this file." if disabled else
                    "Register a local destination to import this file."
                ),
                "sha256": incoming, "binding": None, "registration": suggestion,
            })
            continue
        path = registration.target.path
        approved = approvals.get(key)
        details = {"path": str(store.root / path), "status": "unreadable", "destination": None}
        binding = None
        try:
            details = store.details(path)
            options = {"expected_binding": bindings[key]} if key in bindings else {}
            current = inspect(store, key, approved=approved, transfer=True,
                              expected_path=details["path"], **options)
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


def register_import(store, bundle, key, *, proposal=None, enable_path=None, approvals=None):
    plan = preview(store, bundle, approvals=approvals)
    item = next((row for row in plan if row["id"] == key), None)
    if item is None or item["action"] != "registration-required":
        raise ConfigError("This configuration does not require registration; preview again")
    if item["status"] == "disabled":
        if proposal is not None or enable_path != item["path"]:
            raise ConfigError("Explicitly re-enable the existing local registration")
        store.registry.set_enabled(key, True, expected_disabled_path=enable_path)
    else:
        if (not isinstance(proposal, dict) or set(proposal) != {"path", "name", "category", "syntax"}
                or not all(isinstance(value, str) for value in proposal.values())):
            raise ConfigError("Review the destination path, name, category and syntax")
        store.registry.add(key, archive.portable_file_path(proposal["path"]), imported=True,
                           name=proposal["name"], category=proposal["category"], syntax=proposal["syntax"])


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
    if selected is None:
        eligible = [item for item in plan if item["action"] in ("create", "replace", "unchanged")]
        if not eligible:
            raise ConfigError("No eligible files; resolve blocked or registration-pending entries")
        plan = eligible
    if any(item["action"] in ("blocked", "registration-required") for item in plan):
        raise ConfigError("Import selection has blocked or registration-pending targets; resolve or deselect them")
    results = []
    for item in plan:
        key = item["id"]
        try:
            backup = None
            if item["action"] != "unchanged":
                backup = save(store, key, bundle["configurations"][key]["text"], item["revision"],
                              approved=item["approved_destination"], expected_path=item["path"], reason="import")
        except (ConfigError, OSError) as exc:
            log_failure(_LOG, logging.WARNING, "Import save", exc)
            results.append({"id": key, "action": "failed", "backup": getattr(exc, "backup", None),
                            "error": str(exc)})
        else:
            results.append({"id": key, "action": item["action"], "backup": backup})
    failed = sum(item["action"] == "failed" for item in results)
    _LOG.info("Import apply finished (%d selections, %d failed)", len(results), failed)
    return results
