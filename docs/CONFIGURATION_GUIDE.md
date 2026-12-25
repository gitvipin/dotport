# Configuration guide

## DotPort application preferences

On the first normal command, DotPort creates `~/.dotport/config.ini` and
its parent directory if they are missing. Installation, module imports,
`--help`, and `--version` do not initialize preferences or create logs.
The generated UTF-8 INI file contains these defaults:

```ini
[logging]
level = INFO
file_logging = true
max_bytes = 1048576
backup_count = 3

[ui]
theme = light

[editor]
engine = codemirror
theme = dark
syntax_highlighting = true
```

Choose `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL` (case insensitive).
The INI follows standard ConfigParser rules, including inheritance from
`[DEFAULT]`. An explicit `--log-level` (including `--log-level INFO`) takes
precedence over the configured level for both console and file output, but
is not saved. Existing files containing only `level` remain valid; omitted
settings use the defaults above without rewriting the file.

- `file_logging`: Set to `false` to use only stderr and create no log or lock file.
- `max_bytes`: Positive integer; approximate rollover threshold in bytes.
- `backup_count`: Integer from 1 to 1000; number of numbered backups used by
  rotation. Reducing this setting does not remove older files above the new limit.

Invalid values warn on stderr and fall back to defaults for that setting,
except an invalid `file_logging` value disables persistent logging. An
unreadable or malformed INI also falls back to console-only diagnostics at
`INFO` unless a CLI level is supplied.

Use **Settings** to edit **Appearance**, **Editor**, and **Logging**. General
information and filesystem locations are read-only. **Save Settings** applies
only changed preferences; **Cancel** discards unsaved changes. Merely opening
Settings never rewrites the INI.

With `--root DIRECTORY`, DotPort uses only `DIRECTORY/.dotport/config.ini`
for application preferences; it does not fall back to the home file. The
root must already exist. Use a path without symlink components and a regular
file without hard links. To initialize the file, the `.dotport` directory
must be owned by the invoking user and not writable by group or others.
Settings saves use the same lock and atomic publication as file registration.
Custom registrations and unrelated INI sections and values are preserved.
Pali's INI writer does not preserve comments or exact formatting when a change
is saved; an unchanged save leaves the file intact. If the INI cannot be
parsed or safely opened, correct it manually before saving. CLI overrides are
not saved. These preferences are separate from the developer settings below.

### Application theme

Choose **Light** or **Dark** in **Settings → Appearance**. Saving applies the
theme immediately in that tab. The INI key is `[ui] theme`; the default is
light. Invalid values warn and fall back to light.

The **Editor** section edits these `[editor]` keys:

| Setting | Values | Default |
| --- | --- | --- |
| `engine` | `codemirror`, `native` | `codemirror` |
| `theme` | `dark`, `light` | `dark` |
| `syntax_highlighting` | `true`, `false` | `true` |

Saving editor theme or highlighting applies to editors opened in the current
tab. After changing the engine, use **Reload this tab** to apply it. Reload
other open tabs to pick up changes saved elsewhere. Editor appearance is
independent of `[ui] theme`. Missing settings use the
defaults. Invalid values warn on stderr and use the default for that setting,
without modifying the INI file. The native editor never loads CodeMirror and
does not use the highlighting setting. If CodeMirror fails to load, DotPort
shows a notice and opens the native editor.

CodeMirror highlights shell/Bash, INI-style Git configuration, standard JSON,
and TOML. Vim, Screen and unknown formats open as plain text. JSON with comments
or other extensions is not a separate language mode. Syntax errors do not block
saving. The editor does not autoformat or execute your configuration. An
unchanged save is a no-op; edits preserve LF and uniform CRLF conventions as
before. Files with mixed line endings retain their original bytes when
unchanged; editing them uses the existing newline normalization behavior.

### Persistent diagnostics

Save logging preferences in **Settings → Logging**, then stop and restart
DotPort to apply them. Settings displays the running log level separately from
the saved preference, including whether a CLI override is in effect.

On supported Linux systems, DotPort appends timestamped diagnostics to
`~/.dotport/dotport.log` (or `DIRECTORY/.dotport/dotport.log` with `--root`).
The default is approximately 1 MiB per log with three backups,
`dotport.log.1` through `dotport.log.3`. Stderr diagnostics still work as
before, and command results stay on stdout.

The application directory must be owned by the invoking user, have mode
`0700`, and be reached without symlinks. The directory is the access
boundary: Pali's rollover can create active logs that later become backups
with mode `0644` under a `022` umask. Do not make the directory accessible to
other users or move logs to a shared location. DotPort does not change the
process umask or repair permissions.

Only one process per application directory can write logs. A second process
continues with stderr without waiting for the log lock. The kernel releases
ownership on exit, including crashes; do not delete `dotport.log.lock` while
DotPort is running. Unsafe or unavailable destinations cause a warning and
console fallback. Persistent logging requires Linux `/proc` descriptor paths,
working advisory file locks, and a umask that masks group and other write
bits. macOS and unsupported environments use console diagnostics only.

If the file exists but is empty, check the effective `[logging]` values
(`file_logging` and `level`) and restart DotPort after changing them. A
`WARNING` level intentionally filters normal startup and shutdown `INFO`
records. DotPort falls back to stderr when the application directory is not
private, the process umask cannot protect rotated files (use `022` or `077`,
not `002`), or another process owns the single-writer lock. The Settings page
reports whether persistent logging is active; these checks never modify an
existing log, configuration, directory mode, or process umask.

## Supported developer configurations

Paths are relative to the selected root (usually your home). Files can be missing and developer tools do not need to be installed. The table lists the default registrations; use `dotport files list` for the effective registry, including disabled entries. DotPort manages whole UTF-8 text files without parsing or reformatting tool syntax.

In **Config Files**, the **Managed** tab groups enabled, non-missing
registrations by category and tool. The **Discovered** tab lists eligible files
that aren't actively managed. The **Missing** tab lists absent paths, including
known paths that aren't registered. See the [user guide](USER_GUIDE.md#manage-configurations)
for registering paths, choosing categories and explicitly creating a missing file.

| Previous UI group | New category → tool | Unchanged CLI IDs and paths | File relationship |
| --- | --- | --- | --- |
| Aliases | Shell → Aliases | `alias`: `.aliases`; `alias-local`: `.aliases_local` | Shared aliases and local additions. |
| Shell | Shell → Bash | `bash`: `.bashrc`; `bash-profile`: `.bash_profile` | Interactive startup and login files. The startup template can source both alias files. |
| Git | Development tools → Git | `git`: `.gitconfig`; `git-xdg`: `.config/git/config`; `git-local`: `.gitconfig_local` | Home and XDG preferences, plus local overrides included by the home template. |
| Vim | Development tools → Vim | `vim`: `.vimrc`; `vim-dir`: `.vim/vimrc` | Two independently managed Vim startup locations. |
| Screen | Development tools → Screen | `screen`: `.screenrc` | Single user preferences file. |
| VS Code | Editors → VS Code | `vscode`: `settings.json`; `vscode-keys`: `keybindings.json` | Separate [settings](https://code.visualstudio.com/docs/configure/settings) and [shortcuts](https://code.visualstudio.com/docs/configure/keybindings) in the same user directory. |
| Codex | AI tools → Codex | `codex`: `.codex/config.toml` | Single [user settings](https://developers.openai.com/codex/config-basic/) file. |
| Claude | AI tools → Claude Code | `claude`: `.claude/settings.json` | Single [user settings](https://code.claude.com/docs/en/settings) file. |

The VS Code user directory is `.config/Code/User/` on Linux and
`Library/Application Support/Code/User/` on macOS.

DotPort lists candidates independently rather than guessing which tool rules win. Default stable user paths are supported; project scopes, VS Code profiles/Insiders, and custom app environment directories such as `XDG_CONFIG_HOME`, `CODEX_HOME` or `CLAUDE_CONFIG_DIR` are not resolved. macOS normally starts zsh, so a Bash template only applies in Bash.

Templates replace the selected file, not merge keys. Prefer `edit` to keep unrelated settings and personal overrides. Keep identities, access tokens, API keys, private host names and local paths out of portable profiles. Dedicated auth, session, history, hook, rule and conversation files are outside the catalog. Allowed settings files can still reference plugins, includes, commands or hooks that another tool runs later; review before starting that tool. DotPort never evaluates the content.

## Known locations for read-only discovery

The discovery interface recognizes the existing managed paths above and the
additional user-level locations below. These additional candidates are
**not registered by default**. They can appear as unmanaged in `dotport discover`, but are not available for editing, backup or transfer until explicitly registered. Paths are relative to the selected root. The probe
does not execute startup files, interpret includes, inspect project settings,
or follow custom configuration-home environment variables.

| Tool | Discovery-only IDs and paths | Source |
| --- | --- | --- |
| Bash and shell login profiles | `bash-login`: `.bash_login`; `bash-logout`: `.bash_logout`; `profile`: `.profile` | [Bash reference manual](https://www.gnu.org/software/bash/manual/bash.pdf#page=106) |
| Bash aliases | `bash-aliases`: `.bash_aliases` (a Debian Bash convention, not a Bash startup file on its own) | [Debian Bash skeleton](https://sources.debian.org/src/bash/5.2.37-2/debian/skel.bashrc/) |
| Zsh | `zsh`: `.zshrc`; `zsh-env`: `.zshenv`; `zsh-profile`: `.zprofile`; `zsh-login`: `.zlogin`; `zsh-logout`: `.zlogout` | [Zsh startup files](https://zsh.sourceforge.io/Doc/Release/Files.html) |
| Tmux | `tmux`: `.tmux.conf`; `tmux-xdg`: `.config/tmux/tmux.conf` | [Tmux manual](https://github.com/tmux/tmux/blob/master/tmux.1) |
| Cursor (Linux/macOS) | `cursor-hooks`: `.cursor/hooks.json` (user hooks, not the hook scripts) | [Cursor support](https://forum.cursor.com/t/inconsistent-working-directory-for-plugin-hook-commands/153236/3) |
| Kiro CLI | `kiro-cli`: `.kiro/settings/cli.json` | [Kiro settings reference](https://kiro.dev/docs/cli/reference/settings/) |
| IBM Bob Shell | `ibm-bob`: `.bob/settings/settings.json` | [IBM Bob Shell settings](https://bob.ibm.com/docs/shell/configuration/configuring) |
| GitHub Copilot CLI | `copilot-cli`: `.copilot/settings.json` (not the internal `config.json`) | [GitHub Copilot CLI configuration reference](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-config-dir-reference) |
| OpenSSH | `ssh`: `.ssh/config` (not private keys or other SSH files) | [OpenSSH client configuration manual](https://man.openbsd.org/ssh_config) |

Standalone desktop preference locations for Cursor, Kiro, IBM Bob, and
Copilot were not added. The listed files are scoped to the documented hook
or command-line configuration; they do not represent every setting for
those tools or resolve which startup file takes precedence.


## Managing registrations

Use `dotport discover` to find existing known files. For example:

```sh
dotport files manage zsh
dotport files add my-profile .init.py --name "My Python Profile" --category Custom --syntax python
dotport files update my-profile --syntax text
dotport files remove my-profile
dotport files enable my-profile
```

`files manage` needs an existing supported candidate. `files add` also
accepts a missing root-relative file path, but does not create that file.
Removing a registration disables it without touching the file or existing
backups; the ID and normalized path remain reserved. Re-enable the entry to
restore from its backups. New registrations cannot follow links outside the
root. DotPort state and known credential, history and session stores cannot
be registered. SSH client configuration can be registered for local use;
the existing SSH transfer restriction still applies.

Registrations are saved in the same root's `.dotport/config.ini`:

```ini
[files.my-profile]
path = .init.py
name = My Python Profile
category = Custom
syntax = python
enabled = true

[files.git]
name = My Git settings
enabled = false
```

Use lowercase IDs with letters, digits, hyphens and underscores, beginning
with a letter or digit. Registration fields do not inherit from `[DEFAULT]`.
For original built-in IDs, the path is fixed and omitted metadata retains
its defaults. Use stable IDs for custom files; the CLI only updates metadata,
not the path. Syntax hints `shell`, `ini`, `json`, `jsonc` and `toml` use the
existing editor modes, subject to the application preferences. Other hints,
including `text`, use plain text. Registration changes preserve unrelated
INI sections, keys and values; explicit CLI updates may reformat the INI
and omit comments. Invalid registration data is rejected rather than
silently enabling or replacing entries.
