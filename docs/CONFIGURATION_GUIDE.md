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

With `--root DIRECTORY`, DotPort uses only `DIRECTORY/.dotport/config.ini`
for application preferences; it does not fall back to the home file. The
root must already exist. Use a path without symlink components and a regular
file without hard links. To initialize the file, the `.dotport` directory
must be owned by the invoking user and not writable by group or others.
DotPort never replaces or repairs an existing file, and CLI overrides are
not saved. These preferences are separate from the developer settings below.

### Application theme

Set `theme = light` or `theme = dark` in the `[ui]` section and restart
`dotport ui`. The current theme is shown in **Settings**. Missing settings
use light; invalid values warn on stderr and also use light. DotPort does
not rewrite existing INI files.

The **Settings** screen shows the configured editor preferences. Edit the
`[editor]` section and restart DotPort to apply changes:

| Setting | Values | Default |
| --- | --- | --- |
| `engine` | `codemirror`, `native` | `codemirror` |
| `theme` | `dark`, `light` | `dark` |
| `syntax_highlighting` | `true`, `false` | `true` |

Editor appearance is independent of `[ui] theme`. Missing settings use the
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

## Supported developer configurations

Paths are relative to the selected root (usually your home). Files can be missing and developer tools do not need to be installed. DotPort manages whole UTF-8 text files without parsing or reformatting tool syntax.

In **Configurations**, expand a category and open a file under its tool. Files found
on disk appear first within a tool. Unsupported paths remain visible with
their status. Missing supported files are grouped under a collapsed
**Missing configurations** section within each tool.
Search by category, tool, file name or path. Matching files stay under their
category and tool. Open a missing file’s row and choose **Create file** or
**Create from template** when offered; the editor opens only after creation.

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
**not registered** and do not appear in the CLI or UI configuration lists,
backups, or transfers. Paths are relative to the selected root. The probe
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
