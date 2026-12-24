"""Discovery fixtures never inspect the invoking user's environment."""

from dataclasses import replace
import errno
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dotport.catalog import Target, known_targets, targets
from dotport.config import ConfigError, ConfigStore, revision
from dotport.discovery import discover_candidates
from dotport.workflows import export_bundle, inspect, inventory, preview


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.root = self.base / "root"
        self.root.mkdir()
        self.store = ConfigStore(self.root)

    def write(self, path, data=b"# fixture\n"):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        return file

    def candidates(self, **options):
        return {item.id: item for item in discover_candidates(self.store, **options)}

    def test_legacy_registry_is_unchanged(self):
        expected = {
            "alias": ("Aliases", ".aliases"),
            "alias-local": ("Aliases", ".aliases_local"),
            "bash": ("Shell", ".bashrc"),
            "bash-profile": ("Shell", ".bash_profile"),
            "git": ("Git", ".gitconfig"),
            "git-xdg": ("Git", ".config/git/config"),
            "git-local": ("Git", ".gitconfig_local"),
            "vim": ("Vim", ".vimrc"),
            "vim-dir": ("Vim", ".vim/vimrc"),
            "screen": ("Screen", ".screenrc"),
            "vscode": ("VS Code", ".config/Code/User/settings.json"),
            "vscode-keys": ("VS Code", ".config/Code/User/keybindings.json"),
            "codex": ("Codex", ".codex/config.toml"),
            "claude": ("Claude", ".claude/settings.json"),
        }
        linux = targets("linux")
        self.assertEqual({key: (item.category, item.path) for key, item in linux.items()}, expected)
        mac = targets("darwin")
        for key in linux:
            with self.subTest(key=key):
                self.assertEqual(known_targets("linux")[key], linux[key])
                self.assertEqual(known_targets("darwin")[key], mac[key])
                self.assertEqual(mac[key].path, linux[key].path.replace(
                    ".config/Code/", "Library/Application Support/Code/"))

    def test_present_missing_and_syntax_metadata_without_reading(self):
        for key in ("bash", "git", "vscode", "codex", "claude", "zsh", "tmux-xdg",
                    "cursor-hooks", "kiro-cli", "ibm-bob", "copilot-cli", "ssh"):
            self.write(known_targets()[key].path, b"\xff")
        paths = set(self.root.rglob("*"))
        before = {path: path.stat() for path in paths}
        with patch.object(self.store, "_read_location", side_effect=AssertionError("read content")):
            results = self.candidates()
            self.assertEqual(discover_candidates(self.store), tuple(results.values()))
        self.assertEqual({path: path.stat() for path in paths}, before)
        self.assertEqual(set(self.root.rglob("*")), paths)
        for key, category, tool, syntax in [
            ("bash", "Shell", "Bash", "shell"),
            ("git", "Git", "Git", "ini"),
            ("vscode", "VS Code", "VS Code", "jsonc"),
            ("codex", "Codex", "Codex", "toml"),
            ("claude", "Claude", "Claude Code", "json"),
            ("zsh", "Shell", "Zsh", "shell"),
            ("tmux-xdg", "Development tools", "Tmux", "tmux"),
            ("cursor-hooks", "AI tools", "Cursor", "json"),
            ("kiro-cli", "AI tools", "Kiro", "json"),
            ("ibm-bob", "AI tools", "IBM Bob", "json"),
            ("copilot-cli", "AI tools", "GitHub Copilot", "jsonc"),
            ("ssh", "Remote access", "OpenSSH", "ssh-config"),
        ]:
            with self.subTest(key=key):
                item = results[key]
                self.assertEqual((item.target.category, item.target.tool, item.target.syntax),
                                 (category, tool, syntax))
                self.assertEqual((item.source, item.status, item.managed),
                                 ("builtin", "present", key in targets()))
        self.assertEqual((results["alias"].status, results["alias"].managed), ("missing", True))
        self.assertEqual((results["profile"].status, results["profile"].managed), ("missing", False))
        self.assertEqual(self.store.backups(), [])

    def test_unsupported_and_unreadable_paths(self):
        (self.root / ".zshrc").mkdir()
        self.write(".bash_login").chmod(0)
        self.write(".config")
        self.write(".bob/settings/settings.json")
        stat = os.stat

        def guarded_stat(path, *args, **kwargs):
            if path == "settings" and kwargs.get("dir_fd") is not None:
                raise PermissionError(errno.EACCES, "synthetic unreadable directory")
            return stat(path, *args, **kwargs)

        with patch("dotport.config.os.stat", side_effect=guarded_stat):
            results = self.candidates()
        self.assertEqual(results["zsh"].status, "unsupported")
        self.assertEqual(results["bash-login"].status, "unreadable")
        self.assertEqual(results["tmux-xdg"].status, "unsupported")
        self.assertEqual(results["ibm-bob"].status, "unreadable")
        self.assertEqual(results["kiro-cli"].status, "missing")

    def test_links_stay_in_root_and_do_not_expand_management(self):
        local = self.write("dotfiles/zsh")
        self.write("dotfiles/tmux.conf")
        outside = self.base / "outside"
        outside.write_text("# outside\n")
        (self.root / ".zshrc").symlink_to(local)
        (self.root / ".zprofile").symlink_to("dotfiles/not-there")
        (self.root / ".zshenv").symlink_to(".zshenv")
        (self.root / ".zlogin").symlink_to(outside)
        (self.root / ".zlogout").symlink_to("../outside")
        (self.root / ".config").mkdir()
        (self.root / ".config/tmux").symlink_to("../dotfiles", target_is_directory=True)
        result = self.candidates()
        self.assertEqual({key: result[key].status for key in (
            "zsh", "zsh-profile", "zsh-env", "zsh-login", "zsh-logout", "tmux-xdg",
        )}, {
            "zsh": "symlink", "zsh-profile": "broken", "zsh-env": "circular",
            "zsh-login": "unsupported", "zsh-logout": "unsupported", "tmux-xdg": "symlink",
        })
        self.assertEqual(self.store.status(".zshrc"), "unsupported")
        self.assertEqual(outside.read_text(), "# outside\n")

    def test_private_paths_are_not_candidates_or_valid_link_destinations(self):
        private = (".ssh/id_ed25519", ".bob/settings/auth-secrets.json", ".codex/auth.json",
                   ".copilot/config.json", ".copilot/session-state/fixture.json",
                   ".git-credentials", ".bash_history", "keys/fixture.pem", ".dotport/config.ini")
        for path in private:
            self.write(path, b"fixture")
        self.write(".ssh/config", b"Host fixture\n")
        (self.root / ".zshrc").symlink_to(".ssh/id_ed25519")
        (self.root / ".zlogin").symlink_to(".bob/settings/auth-secrets.json")
        proposals = [(f"private-{i}", Target("Other", "Private fixture", path))
                     for i, path in enumerate(private)]
        result = self.candidates(providers={"fixture": lambda root: proposals})
        self.assertFalse(any(key.startswith("private-") for key in result))
        self.assertEqual(result["ssh"].status, "present")
        self.assertEqual(result["zsh"].status, "unsupported")
        self.assertEqual(result["zsh-login"].status, "unsupported")

    def test_provider_deduplication_validation_and_root_scope(self):
        other = self.base / "other"
        other.mkdir()
        (other / "example.conf").write_text("# other root\n")
        target = Target("Other", "Example", "example.conf", tool="Fixture", syntax="ini")

        def proposals(root):
            self.assertEqual(root, self.root)
            return [
                ("git", replace(target, path="different")),
                ("git-duplicate", replace(target, path="./.gitconfig")),
                ("example", replace(target, path="./example.conf")),
                ("example-duplicate", target),
                ("escape", replace(target, path="../other/example.conf")),
                ("absolute", replace(target, path=str(other / "example.conf"))),
            ]

        result = self.candidates(providers={"fixture": proposals, "later": lambda root: [("example", target)]})
        self.assertEqual(list(result), [*known_targets(), "example"])
        self.assertEqual(result["git"].source, "builtin")
        self.assertEqual((result["example"].target, result["example"].source, result["example"].status),
                         (target, "fixture", "missing"))
        self.assertFalse(result["example"].managed)
        alternate = discover_candidates(ConfigStore(other), providers={"fixture": lambda root: [("example", target)]})
        self.assertEqual(alternate[-1].status, "present")

    def test_discovery_does_not_register_back_up_or_transfer_candidates(self):
        self.write(".zshrc")
        self.write(".ssh/config")
        self.write(".aliases")
        self.assertEqual(self.store.discover(), {"alias": (".aliases",)})
        self.assertEqual({item["id"] for item in inventory(self.store)}, set(targets()))
        for key in ("zsh", "ssh"):
            self.assertFalse(self.candidates()[key].managed)
            with self.assertRaisesRegex(ConfigError, "Unknown configuration ID"):
                inspect(self.store, key)
            with self.assertRaisesRegex(ConfigError, "Unknown configuration ID"):
                export_bundle(self.store, [key])
            pending, = preview(self.store, {"format": "dotport", "version": 1, "configurations": {
                key: {"text": "# Synthetic", "sha256": revision(b"# Synthetic")},
            }})
            self.assertEqual(pending["action"], "registration-required")
            self.assertNotIn(key, self.store.registry.active())
        self.assertEqual(set(export_bundle(self.store, ["alias"])["configurations"]), {"alias"})
        self.assertEqual(self.store.backups(), [])
