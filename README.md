# DotPort 0.3.0

**Your environment. Everywhere.**

DotPort moves selected developer settings from one machine to another. It also lets you discover, edit, back up, and restore those settings locally. It runs on Linux and macOS with Python 3.10+ and uses Pali 2.0.0 for [application preferences](docs/CONFIGURATION_GUIDE.md#dotport-application-preferences), console diagnostics, and [persistent logs on supported Linux systems](docs/CONFIGURATION_GUIDE.md#persistent-diagnostics).

## Installation and upgrade

Install DotPort 0.3.0 in an activated virtual environment:

```sh
pip install dotport==0.3.0
dotport ui
```

Open the exact loopback URL printed by `dotport ui`.

To upgrade from DotPort 0.2.0, run this in the same environment where DotPort is installed:

```sh
pip install --upgrade dotport==0.3.0
```

To install from source instead, run `python -m pip install .` from the DotPort checkout. Use `dotport --version` to check the installed version.

## Move to a new machine

1. **Old machine:** Open **Transfer → Export**, select your files or categories, and approve any external symlink destinations you recognize. Use **Review selected files** to examine the complete text, then **Download ZIP**.
2. **Transfer:** Copy the ZIP to the new machine using a method you trust. The ZIP is **not encrypted**. DotPort blocks common credential patterns, but detection is best-effort. Embedded usernames, hosts, and paths are not removed or rewritten.
3. **New machine:** Install DotPort and run `dotport ui`. Open **Transfer → Import**, select or drop the ZIP, and choose **Preview import**.
4. Select the changes to apply and confirm. DotPort backs up existing files before replacing them and reports the outcome for each selected item. Existing destination symlinks are preserved; source symlinks are not recreated.
5. Review any machine-specific paths before launching the tools that use the imported settings.

### CLI equivalent

```sh
# Old machine
dotport discover
dotport export my-environment.zip alias bash git vim --review-only
dotport view git
dotport export my-environment.zip alias bash git vim

# New machine
dotport import my-environment.zip
dotport import my-environment.zip --apply
# Or apply just a subset:
dotport import my-environment.zip --select alias --select vim --apply
```

A safe trial uses an isolated configuration root: `demo_root="$(mktemp -d)"`, then `dotport --root "$demo_root" ui --port 0`.

## What DotPort manages

The shared CLI/UI catalog covers shell aliases, Bash, Git, Vim, Screen, VS Code settings and keybindings, Codex, and Claude Code. DotPort transfers selected whole UTF-8 files, including their line endings, and still supports legacy `dotport.json` bundles. It uses Python's standard library and native HTML, CSS, and JavaScript. The browser connects only to the local loopback server. No account, telemetry, cloud storage, or external API is used.

DotPort does not discover arbitrary files, copy application history or auth stores, install tools, merge preferences, reproduce source symlinks, or support Windows. A ZIP contains configuration text, not an entire machine image. Only supported default user paths are mapped; application- and project-specific overrides are not discovered.

## Documentation

- [User guide](docs/USER_GUIDE.md) · [CLI reference](docs/CLI_REFERENCE.md) · [Configuration support matrix](docs/CONFIGURATION_GUIDE.md)
- [Migration and ZIP format](docs/MIGRATION.md) · [Backup and recovery](docs/RECOVERY.md) · [Privacy and security](docs/PRIVACY.md)
- [Architecture](docs/ARCHITECTURE.md) · [Development and release checklist](docs/DEVELOPMENT.md) · [Changelog](CHANGELOG.md)

DotPort is released under the [MIT License](LICENSE).
