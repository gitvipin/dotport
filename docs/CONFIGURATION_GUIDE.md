# Supported configurations

Paths are relative to the selected root (usually your home). Files can be missing and developer tools do not need to be installed. DotPort manages whole UTF-8 text files without parsing or reformatting tool syntax.

| Category | IDs and paths | Format / example |
| --- | --- | --- |
| Aliases | `alias`: `.aliases`; `alias-local`: `.aliases_local` | Shell; neutral shared template. |
| Bash | `bash`: `.bashrc`; `bash-profile`: `.bash_profile` | Bash; optional interactive startup template sources both alias files. |
| Git | `git`: `.gitconfig`; `git-xdg`: `.config/git/config`; `git-local`: `.gitconfig_local` | Git config; the template for `git` includes the local override. |
| Vim | `vim`: `.vimrc`; `vim-dir`: `.vim/vimrc` | Vimscript; independent minimal example for `vim`. |
| Screen | `screen`: `.screenrc` | GNU Screen syntax; personal preferences template. |
| VS Code | `vscode` and `vscode-keys`: `settings.json` and `keybindings.json` under Linux `.config/Code/User/` or macOS `Library/Application Support/Code/User/` | JSON with comments accepted by VS Code; template for settings. See [VS Code settings](https://code.visualstudio.com/docs/configure/settings) and [keybindings](https://code.visualstudio.com/docs/configure/keybindings). |
| Codex | `codex`: `.codex/config.toml` | TOML; neutral starter. See [Codex configuration basics](https://developers.openai.com/codex/config-basic/). |
| Claude Code | `claude`: `.claude/settings.json` | Strict JSON; neutral empty object. See [Claude Code settings](https://code.claude.com/docs/en/settings). |

DotPort lists candidates independently rather than guessing which tool rules win. Default stable user paths are supported; project scopes, VS Code profiles/Insiders, and custom app environment directories such as `XDG_CONFIG_HOME`, `CODEX_HOME` or `CLAUDE_CONFIG_DIR` are not resolved. macOS normally starts zsh, so a Bash template only applies in Bash.

Templates replace the selected file, not merge keys. Prefer `edit` to keep unrelated settings and personal overrides. Keep identities, access tokens, API keys, private host names and local paths out of portable profiles. Dedicated auth, session, history, hook, rule and conversation files are outside the catalog. Allowed settings files can still reference plugins, includes, commands or hooks that another tool runs later; review before starting that tool. DotPort never evaluates the content.

The browser highlights shell, JSON/JSONC, TOML, Git and Vim syntax for reading. Use **Edit file** for the complete plain-text editor. Large files use plain text in both modes to keep the interface responsive.
