# DotPort

**Your environment. Everywhere.**

DotPort discovers, manages, backs up, and moves selected developer settings. v0.1.0 is a local-first CLI and browser UI for Linux and macOS. It requires Python 3.10 or newer and has no third-party runtime dependencies.

## Start locally

Install from this checkout in a virtual environment:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install .
dotport --help
dotport discover
dotport ui
```

Open the exact loopback URL printed by `dotport ui`. DotPort uses your home directory by default. To try it without touching existing settings, create and use a separate root:

```sh
demo_root="$(mktemp -d)"
printf '# Example Bash settings\n' > "$demo_root/.bashrc"
dotport --root "$demo_root" discover
dotport --root "$demo_root" ui --port 0
```

## What works in v0.1.0

- Discover supported Bash, aliases, Git, Vim, Screen, VS Code, Codex, and Claude Code settings from a fixed catalog.
- View, edit, save, or load starter templates for supported UTF-8 files. CLI and UI use the same rules, including explicit approval of external symlink destinations for individual operations.
- Back up and restore files under the selected root. Backups contain the original configuration data and stay local.
- Export selected files to a `dotport.json` bundle and preview an import before applying it. Bundles contain configuration text; review them before sharing. The credential filter is not a complete secret scanner.

DotPort uses its own manifest and backup directory names. It does not automatically import legacy Pandora manifests or backup stores.

## Not implemented

Automatic sync, scheduled backups, arbitrary file discovery, per-setting merges, and Windows support are not available in v0.1.0.

See the [user guide](docs/USER_GUIDE.md), [CLI reference](docs/CLI_REFERENCE.md), [supported configurations](docs/CONFIGURATION_GUIDE.md), and [architecture](docs/ARCHITECTURE.md).

## Local checks

```sh
PYTHONPATH=src python -m unittest discover -s tests -v
python -m build
```

The build command uses the separately installed `build` frontend; it is not needed to run DotPort.

## License

DotPort is released under the [MIT License](LICENSE).