"""Registry and workflow integration using only temporary roots."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dotport import ConfigError, ConfigStore, workflows as flow
from dotport.app_config import load_app_config, read_registry_ini
from dotport.catalog import targets
from dotport.discovery import discover_candidates


class RegistryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.root = self.base / "root"
        self.root.mkdir()
        self.store = ConfigStore(self.root)
        self.registry = self.store.registry
        self.ini = self.root / ".dotport" / "config.ini"

    def config(self, text):
        self.ini.parent.mkdir(mode=0o700, exist_ok=True)
        self.ini.write_text(text, encoding="utf-8")

    def cli(self, *args, code=0):
        result = subprocess.run([sys.executable, "-m", "dotport", "--root", str(self.root), *args],
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stdout

    def test_defaults_and_discovered_registration(self):
        self.assertEqual(self.registry.active(), targets())
        self.assertFalse(self.ini.exists())
        self.assertNotIn("zsh", self.registry.active())
        with self.assertRaisesRegex(ConfigError, "missing"):
            self.registry.manage("zsh")
        (self.root / ".zshrc").write_text("# fixture\n")
        self.registry.manage("zsh", name="My Zsh", category="Personal")
        reopened = ConfigStore(self.root)
        self.assertEqual(reopened.registry.active()["zsh"].label, "My Zsh")
        zsh = next(item for item in discover_candidates(reopened) if item.id == "zsh")
        self.assertTrue(zsh.managed)
        self.assertEqual(flow.inspect(reopened, "zsh")["content"], "# fixture\n")
        self.assertEqual(self.store.backups(), [])

    def test_metadata_update_keeps_unrelated_ini_values_and_unknown_keys(self):
        self.config("[DEFAULT]\nExternalDefault = Keep\n"
                    "[logging]\nlevel = WARNING\n[ui]\ntheme = dark\n"
                    "[editor]\nengine = native\n"
                    "[unrelated]\nExactCase = preserve %% literal\n"
                    "[files.git]\nExtraKey = custom\n")
        self.registry.update("git", name="Git 100% mine", category="Work", syntax="text")
        config = load_app_config(self.root)
        self.assertEqual((config.log_level, config.theme, config.editor_engine), ("WARNING", "dark", "native"))
        parsed = read_registry_ini(self.root)
        self.assertEqual(parsed["unrelated"]["ExactCase"], "preserve % literal")
        self.assertEqual(parsed["files.git"]["ExtraKey"], "custom")
        self.assertEqual(parsed.defaults()["ExternalDefault"], "Keep")
        git = self.registry.active()["git"]
        self.assertEqual((git.label, git.category, git.syntax, git.template),
                         ("Git 100% mine", "Work", "text", "gitconfig"))

    def test_remove_and_reenable_keep_file_and_backup(self):
        self.registry.add("scratch", "scratch.conf")
        file = self.root / "scratch.conf"
        self.assertFalse(file.exists())
        flow.save(self.store, "scratch", "original", None)
        old = flow.inspect(self.store, "scratch")
        backup = flow.save(self.store, "scratch", "edited", old["revision"])
        self.registry.set_enabled("scratch", False)
        self.assertNotIn("scratch", self.registry.active())
        with self.assertRaisesRegex(ConfigError, "Unknown configuration ID"):
            flow.inspect(self.store, "scratch")
        self.assertEqual(file.read_bytes(), b"edited")
        self.assertIn(backup, {entry["id"] for entry in self.store.backups()})
        candidate = next(item for item in discover_candidates(self.store) if item.id == "scratch")
        self.assertFalse(candidate.managed)
        self.assertEqual(candidate.status, "present")
        self.registry.set_enabled("scratch", True)
        self.store.restore(flow.target(self.store, "scratch").path, backup)
        self.assertEqual(file.read_bytes(), b"original")
        self.registry.set_enabled("git", False)
        self.assertNotIn("git", ConfigStore(self.root).registry.active())

    def test_duplicate_paths_tombstones_and_invalid_paths(self):
        self.registry.add("one", "a//./file.txt")
        self.assertEqual(self.registry.active()["one"].path, "a/file.txt")
        self.registry.set_enabled("one", False)
        with self.assertRaisesRegex(ConfigError, "ID is already registered"):
            self.registry.add("one", "other")
        with self.assertRaisesRegex(ConfigError, "path is already registered"):
            self.registry.add("two", "a/file.txt")
        (self.root / "directory").mkdir()
        for path in ("../escape", "/absolute", "C:/outside", ".dotport/config.ini",
                     ".dotport-backups/record", ".ssh/id_ed25519", ".codex/auth.json", "directory"):
            with self.subTest(path=path), self.assertRaises(ConfigError):
                self.registry.add("invalid", path)
        status = self.registry.add("ssh", ".ssh/config")
        self.assertTrue(status.enabled)
        (self.root / ".ssh").mkdir()
        (self.root / ".ssh/config").write_text("Host fixture\n")
        with self.assertRaisesRegex(ConfigError, "stores cannot be transferred"):
            flow.export_bundle(self.store, ["ssh"])

    def test_malformed_registry_never_partially_loads_or_rewrites(self):
        for invalid in (
            "[files.bad]\nname = No path\n",
            "[files.git]\npath = alternate\n",
            "[files.bad]\npath = .gitconfig\n",
            "[files.bad]\npath = valid\nenabled = typo\n",
            "[files.bad]\npath = valid\npath = duplicate\n",
            "[files.bad]\npath = %invalid\n",
            "[DEFAULT]\npath = inherited\n[files.bad]\nname = Explicit\n",
        ):
            with self.subTest(ini=invalid):
                self.config(invalid)
                with self.assertRaises(ConfigError):
                    self.registry.active()
                with self.assertRaises(ConfigError):
                    self.registry.add("extra", ".extra")
                self.assertEqual(self.ini.read_text(), invalid)

    def test_concurrent_registry_updates_merge_and_do_not_overwrite_external_change(self):
        def register(index):
            ConfigStore(self.root).registry.add(f"fixture-{index}", f"settings/{index}")

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(register, range(20)))
        self.assertTrue(all(f"fixture-{index}" in self.registry.active() for index in range(20)))
        self.assertEqual(len(self.registry.active()), 20 + len(targets()))
        self.assertEqual(sorted(path.name for path in self.ini.parent.iterdir()), ["config.ini"])

        from dotport.app_config import _publish_ini

        def concurrent_edit(*args, **kwargs):
            self.ini.write_text("[ui]\ntheme = dark\n")
            return _publish_ini(*args, **kwargs)

        with patch("dotport.app_config._publish_ini", side_effect=concurrent_edit):
            with self.assertRaisesRegex(ConfigError, "Cannot update"):
                self.registry.add("conflict", "conflict")
        self.assertEqual(self.ini.read_text(), "[ui]\ntheme = dark\n")

    def test_custom_links_accept_in_root_but_never_external_or_private_retarget(self):
        target = self.root / "actual"
        target.write_text("first")
        link = self.root / "link.conf"
        link.symlink_to("actual")
        external = self.base / "external"
        external.write_text("external")
        (self.root / "unsafe.conf").symlink_to(external)
        with self.assertRaisesRegex(ConfigError, "unsupported"):
            self.registry.add("unsafe", "unsafe.conf")
        self.registry.add("linked", "link.conf")
        opened = flow.inspect(self.store, "linked")
        self.assertEqual(opened["status"], "symlink")
        backup = flow.save(self.store, "linked", "second", opened["revision"])
        self.store.restore("link.conf", backup)
        self.assertEqual(target.read_text(), "first")
        self.assertTrue(link.is_symlink())
        link.unlink()
        link.symlink_to(external)
        with self.assertRaisesRegex(ConfigError, "unsupported"):
            flow.save(self.store, "linked", "refused", opened["revision"], approved=str(external))
        self.assertEqual(external.read_text(), "external")
        link.unlink()
        (self.root / ".ssh").mkdir()
        private = self.root / ".ssh/id_ed25519"
        private.write_text("private fixture")
        link.symlink_to(private)
        self.assertEqual(flow.inspect(self.store, "linked")["status"], "unsupported")
        self.assertEqual(private.read_text(), "private fixture")

    def test_custom_archive_requires_local_registration_and_rechecks_revision(self):
        self.registry.add("custom", ".custom", syntax="ini")
        data = "[section]\r\nkey = café\r\n"
        flow.save(self.store, "custom", data, None)
        with self.assertRaisesRegex(ConfigError, "changed"):
            flow.save(self.store, "custom", "stale", None)
        bundle = flow.export_bundle(self.store, ["custom"])
        self.assertNotIn("path", bundle["configurations"]["custom"])
        bundle["configurations"]["custom"]["path"] = "ignored"
        other = self.base / "other"
        other.mkdir()
        destination = ConfigStore(other)
        pending, = flow.preview(destination, bundle)
        self.assertEqual(pending["action"], "registration-required")
        self.assertEqual(pending["registration"]["path"], "")
        self.assertFalse((other / ".dotport").exists())
        destination.registry.add("custom", "local.conf")
        plan = flow.preview(destination, bundle)
        self.assertEqual(flow.apply(destination, bundle, plan)[0]["action"], "create")
        self.assertEqual((other / "local.conf").read_bytes(), data.encode())
        self.assertFalse((other / "ignored").exists())

    def test_cli_registration_and_editor_save(self):
        self.assertIn("git: .gitconfig [managed]", self.cli("files", "list"))
        (self.root / ".zshrc").write_text("# synthetic zsh\n")
        self.assertIn("[present; unmanaged]", self.cli("discover"))
        self.cli("files", "manage", "zsh")
        self.cli("files", "add", "demo", "demo.conf", "--name", "Example", "--syntax", "ini")
        source = self.base / "fixture"
        source.write_text("# synthetic\n")
        self.cli("save", "demo", str(source))
        self.assertEqual(self.cli("view", "demo"), "# synthetic\n")
        self.cli("files", "update", "demo", "--category", "Local")
        backup = self.cli("backup", "demo").strip()
        self.cli("files", "remove", "demo")
        self.assertIn(backup, self.cli("backups", "demo"))
        self.cli("view", "demo", code=1)
        self.cli("files", "enable", "demo")
        self.cli("restore", "demo", backup)
        self.assertIn("Example / Local / ini", self.cli("files", "list"))
