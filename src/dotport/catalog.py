"""Known configuration paths and the built-in management registry."""

from dataclasses import dataclass
import sys


@dataclass(frozen=True)
class Target:
    category: str
    label: str
    path: str
    template: str | None = None
    tool: str | None = None
    syntax: str = "text"


def targets(platform: str = sys.platform) -> dict[str, Target]:
    """Return the existing managed IDs; discovery does not change this registry."""
    code = "Library/Application Support/Code/User" if platform == "darwin" else ".config/Code/User"
    return {
        "alias": Target("Aliases", "Shared aliases", ".aliases", "aliases", tool="Aliases", syntax="shell"),
        "alias-local": Target("Aliases", "Local aliases", ".aliases_local", tool="Aliases", syntax="shell"),
        "bash": Target("Shell", "Bash startup", ".bashrc", "bashrc", tool="Bash", syntax="shell"),
        "bash-profile": Target("Shell", "Bash login", ".bash_profile", tool="Bash", syntax="shell"),
        "git": Target("Git", "Git preferences", ".gitconfig", "gitconfig", tool="Git", syntax="ini"),
        "git-xdg": Target("Git", "Git XDG preferences", ".config/git/config", tool="Git", syntax="ini"),
        "git-local": Target("Git", "Local Git overrides", ".gitconfig_local", tool="Git", syntax="ini"),
        "vim": Target("Vim", "Vim preferences", ".vimrc", "vimrc", tool="Vim", syntax="vim"),
        "vim-dir": Target("Vim", "Vim directory preferences", ".vim/vimrc", tool="Vim", syntax="vim"),
        "screen": Target("Screen", "Screen preferences", ".screenrc", "screenrc", tool="Screen", syntax="screen"),
        "vscode": Target("VS Code", "User settings", f"{code}/settings.json", "vscode.json", tool="VS Code", syntax="jsonc"),
        "vscode-keys": Target("VS Code", "Keyboard shortcuts", f"{code}/keybindings.json", tool="VS Code", syntax="jsonc"),
        "codex": Target("Codex", "User settings", ".codex/config.toml", "codex.toml", tool="Codex", syntax="toml"),
        "claude": Target("Claude", "Claude Code user settings", ".claude/settings.json", "claude.json", tool="Claude Code", syntax="json"),
    }


def known_targets(platform: str = sys.platform) -> dict[str, Target]:
    """Return managed defaults plus explicit discovery-only locations."""
    known = targets(platform)
    if platform == "darwin" or platform.startswith("linux"):
        known["cursor-hooks"] = Target("AI tools", "User hooks", ".cursor/hooks.json",
                                       tool="Cursor", syntax="json")
    known.update({
        "bash-aliases": Target("Aliases", "Bash aliases", ".bash_aliases", tool="Bash", syntax="shell"),
        "bash-login": Target("Shell", "Bash alternative login profile", ".bash_login",
                             tool="Bash", syntax="shell"),
        "bash-logout": Target("Shell", "Bash logout", ".bash_logout", tool="Bash", syntax="shell"),
        "profile": Target("Shell", "Shell login profile", ".profile", syntax="shell"),
        "zsh": Target("Shell", "Zsh interactive startup", ".zshrc", tool="Zsh", syntax="shell"),
        "zsh-env": Target("Shell", "Zsh environment", ".zshenv", tool="Zsh", syntax="shell"),
        "zsh-profile": Target("Shell", "Zsh login profile", ".zprofile", tool="Zsh", syntax="shell"),
        "zsh-login": Target("Shell", "Zsh login startup", ".zlogin", tool="Zsh", syntax="shell"),
        "zsh-logout": Target("Shell", "Zsh logout", ".zlogout", tool="Zsh", syntax="shell"),
        "tmux": Target("Development tools", "Tmux preferences", ".tmux.conf", tool="Tmux", syntax="tmux"),
        "tmux-xdg": Target("Development tools", "Tmux XDG preferences", ".config/tmux/tmux.conf",
                           tool="Tmux", syntax="tmux"),
        "kiro-cli": Target("AI tools", "Kiro CLI settings", ".kiro/settings/cli.json",
                           tool="Kiro", syntax="json"),
        "ibm-bob": Target("AI tools", "Bob Shell settings", ".bob/settings/settings.json",
                          tool="IBM Bob", syntax="json"),
        "copilot-cli": Target("AI tools", "Copilot CLI settings", ".copilot/settings.json",
                              tool="GitHub Copilot", syntax="jsonc"),
        "ssh": Target("Remote access", "SSH client configuration", ".ssh/config",
                      tool="OpenSSH", syntax="ssh-config"),
    })
    return known
