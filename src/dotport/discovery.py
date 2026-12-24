"""Read-only metadata discovery, separate from the configuration registry."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from .catalog import Target, known_targets
from .config import ConfigError, ConfigStore, _parts, _private_discovery_path

DiscoveryProvider = Callable[[Path], Iterable[tuple[str, Target]]]


@dataclass(frozen=True)
class Candidate:
    id: str
    target: Target
    source: str
    status: str
    managed: bool


def discover_candidates(
    store: ConfigStore, *, providers: Mapping[str, DiscoveryProvider] | None = None,
    registrations=None,
) -> tuple[Candidate, ...]:
    """Inspect explicit root-relative paths, including missing and ineligible entries.

    Trusted providers yield (ID, target) pairs for the supplied root. The
    built-in catalog wins duplicate IDs and normalized paths, followed by
    provider order. Registration is looked up, never inferred from existence.
    """
    registry = store.registry.registrations() if registrations is None else registrations
    active = {entry.target.path for entry in registry.values() if entry.enabled}
    known = known_targets()
    # Keep known suggestions separate, but prefer the configured path for
    # registered IDs and include explicit custom registrations.
    sources = {
        "builtin": ((key, target) for key, target in known.items()
                    if key not in registry or registry[key].target.path == target.path),
        "registry": ((key, entry.target) for key, entry in registry.items()),
    }
    for name, provider in (providers or {}).items():
        if name in sources:
            raise ValueError("The discovery source name is reserved")
        sources[name] = provider(store.root)

    results = []
    seen_ids = set()
    seen_paths = set()
    for source, entries in sources.items():
        for key, target in entries:
            try:
                parts = _parts(target.path)
            except ConfigError:
                continue
            path = "/".join(parts)
            if key in seen_ids or path in seen_paths or _private_discovery_path(parts):
                continue
            seen_ids.add(key)
            seen_paths.add(path)
            try:
                status = store._locate(parts, discovery=True).status
            except OSError:
                status = "unreadable"
            managed = path in active
            results.append(Candidate(key, replace(target, path=path), source, status, managed))
    return tuple(results)
