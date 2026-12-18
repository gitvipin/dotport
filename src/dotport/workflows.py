"""Shared CLI and browser workflows for supported configuration targets."""

import json
import re
from importlib.resources import files

from .catalog import targets
from .config import ConfigError, ConfigStore, revision

CATALOG = targets()
READABLE = ("present", "symlink")
MAX_TEXT = 256 * 1024
MAX_BUNDLE = 8 * 1024 * 1024
_SECRET = re.compile(
    r"""(?im)-----BEGIN [^-\r\n]*PRIVATE KEY-----|"""
    r"""\b[\w.-]*(?:token|password|passwd|api[_-]?key|client[_-]?secret|authorization)"""
    r"""\s*["']?\s*[:=]\s*\S"""
)


def target(key):
    if not isinstance(key, str) or key not in CATALOG:
        raise ConfigError("Unknown configuration ID; use the IDs from 'dotport list'")
    return CATALOG[key]


def inventory(store):
    return [
        {"id": key, "category": item.category, "label": item.label,
         **store.details(item.path),
         "template": bool(item.template)}
        for key, item in CATALOG.items()
    ]


def inspect(store, key, *, approved=None):
    item = target(key)
    details, data, version = store.inspect(item.path, limit=MAX_TEXT, approved=approved)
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


def save(store, key, content, expected, *, approved=None):
    return save_result(store, key, content, expected, approved=approved)["backup"]


def save_result(store, key, content, expected, *, approved=None):
    item = target(key)
    saved = store.write_result(item.path, text_bytes(content), expected=expected,
                               create_parents=True, track_creation=True, approved=approved)
    return {**saved, "content": content}


def template(key):
    name = target(key).template
    if not name:
        raise ConfigError("No template is available for this configuration")
    return files("dotport").joinpath("templates", name).read_text(encoding="utf-8")


def portable_text(content):
    data = text_bytes(content)
    if _SECRET.search(content):
        raise ConfigError("Possible credential in configuration; remove it before transferring")
    return data


def export_bundle(store, keys):
    if not isinstance(keys, list) or not keys or len(keys) > len(CATALOG):
        raise ConfigError("Select one or more configuration IDs explicitly")
    entries = {}
    for key in keys:
        item = inspect(store, key)
        require_editable(item)
        if item["status"] == "missing":
            raise ConfigError(f"Missing configuration: {key}")
        entries[key] = {"text": item["content"], "sha256": revision(portable_text(item["content"]))}
    return {"format": "dotport", "version": 1, "configurations": entries}


def bundle_bytes(bundle):
    data = json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    if len(data) > MAX_BUNDLE:
        raise ConfigError("Bundle exceeds the 8 MiB limit; export fewer configurations")
    return data


def read_bundle(directory):
    try:
        return json.loads(ConfigStore(directory).read("dotport.json", limit=MAX_BUNDLE))
    except (ValueError, RecursionError) as exc:
        raise ConfigError("Expected a valid dotport.json bundle manifest") from exc


def preview(store, bundle):
    if (
        not isinstance(bundle, dict) or bundle.get("format") != "dotport"
        or type(bundle.get("version")) is not int or bundle["version"] != 1
        or not isinstance(bundle.get("configurations"), dict) or not bundle["configurations"]
    ):
        raise ConfigError("Expected a nonempty DotPort version 1 bundle")
    plan = []
    for key, entry in bundle["configurations"].items():
        target(key)
        if not isinstance(entry, dict):
            raise ConfigError("Invalid bundle entry")
        incoming = revision(portable_text(entry.get("text")))
        if incoming != entry.get("sha256"):
            raise ConfigError(f"Bundle checksum does not match: {key}")
        try:
            current = inspect(store, key)
            require_editable(current)
        except (ConfigError, OSError):
            plan.append({"id": key, "action": "blocked", "revision": None})
            continue
        if current["status"] == "missing":
            action = "create"
        else:
            action = "unchanged" if incoming == revision(text_bytes(current["content"])) else "replace"
        plan.append({"id": key, "action": action, "revision": current["revision"]})
    return plan


def apply(store, bundle, reviewed):
    plan = preview(store, bundle)
    if plan != reviewed:
        raise ConfigError("Import plan changed; preview again before applying")
    if any(item["action"] == "blocked" for item in plan):
        raise ConfigError("Import has blocked targets; resolve them before applying")
    results = []
    for item in plan:
        key = item["id"]
        if item["action"] == "unchanged":
            results.append({"id": key, "action": "unchanged", "backup": None})
            continue
        try:
            backup = save(store, key, bundle["configurations"][key]["text"], item["revision"])
        except (ConfigError, OSError) as exc:
            completed = ", ".join(result["id"] for result in results) or "none"
            raise ConfigError(f"Import stopped at {key} (processed: {completed}): {exc}") from exc
        results.append({"id": key, "action": item["action"], "backup": backup})
    return results
