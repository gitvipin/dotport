"""Explicit user-level settings targets. No application state is discovered."""

from dataclasses import dataclass
import sys


@dataclass(frozen=True)
class Target:
    category: str
    label: str
    path: str
    template: str | None = None


def targets(platform: str = sys.platform) -> dict[str, Target]:
    code = "Library/Application Support/Code/User" if platform == "darwin" else ".config/Code/User"
    return {
        "alias": Target("Aliases", "Shared aliases", ".aliases", "aliases"),
        "alias-local": Target("Aliases", "Local aliases", ".aliases_local"),
        "bash": Target("Shell", "Bash startup", ".bashrc", "bashrc"),
        "bash-profile": Target("Shell", "Bash login", ".bash_profile"),
        "git": Target("Git", "Git preferences", ".gitconfig", "gitconfig"),
        "git-xdg": Target("Git", "Git XDG preferences", ".config/git/config"),
        "git-local": Target("Git", "Local Git overrides", ".gitconfig_local"),
        "vim": Target("Vim", "Vim preferences", ".vimrc", "vimrc"),
        "vim-dir": Target("Vim", "Vim directory preferences", ".vim/vimrc"),
        "screen": Target("Screen", "Screen preferences", ".screenrc", "screenrc"),
        "vscode": Target("VS Code", "User settings", f"{code}/settings.json", "vscode.json"),
        "vscode-keys": Target("VS Code", "Keyboard shortcuts", f"{code}/keybindings.json"),
        "codex": Target("Codex", "User settings", ".codex/config.toml", "codex.toml"),
        "claude": Target("Claude", "Claude Code user settings", ".claude/settings.json", "claude.json"),
    }
