"""Root-scoped application preferences, separate from managed files."""

import json
import stat

from .config import APP_STATE, ConfigError, _read, _replace

_DEFAULTS = {"confirm_discard": True}


def _validate(settings):
    if (not isinstance(settings, dict) or settings.keys() != _DEFAULTS.keys()
            or any(type(value) is not bool for value in settings.values())):
        raise ConfigError("Invalid DotPort preferences")
    return settings


def load(store):
    """Return defaults and a warning when saved preferences cannot be used."""
    try:
        with store._state(directory=APP_STATE, create=False) as directory:
            saved = _read(directory, "config.json", 4096)
            if saved is not None:
                if stat.S_IMODE(saved.info.st_mode) != 0o600:
                    raise ConfigError("Preferences must have mode 0600")
                record = json.loads(saved.data)
                if not isinstance(record, dict) or type(record.get("version")) is not int or record["version"] != 1:
                    raise ConfigError("Unsupported preferences version")
                return _validate(record.get("settings")), None
    except FileNotFoundError:
        pass
    except (ValueError, RecursionError, OSError):
        return dict(_DEFAULTS), "Saved preferences could not be read. Using defaults."
    return dict(_DEFAULTS), None


def save(store, settings):
    settings = _validate(settings)
    data = json.dumps({"version": 1, "settings": settings}, indent=2).encode() + b"\n"
    with store._state(directory=APP_STATE) as directory:
        current = _read(directory, "config.json")
        _replace(directory, "config.json", data, 0o600, current)
    return settings
