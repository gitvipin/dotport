"""Read-only metadata discovery, separate from the configuration registry."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from .catalog import Target, known_targets, targets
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
) -> tuple[Candidate, ...]:
    """Inspect explicit root-relative paths, including missing and ineligible entries.

    Trusted providers yield (ID, target) pairs for the supplied root. The
    built-in catalog wins duplicate IDs and normalized paths, followed by
    provider order. Registration is looked up, never inferred from existence.
    """
    registry = targets()
    sources = {"builtin": known_targets().items()}
    for name, provider in (providers or {}).items():
        if name == "builtin":
            raise ValueError("The builtin discovery source name is reserved")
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
            managed = key in registry and registry[key].path == path
            results.append(Candidate(key, replace(target, path=path), source, status, managed))
    return tuple(results)
