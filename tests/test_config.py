import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dotport import ConfigError, ConfigStore
from dotport.catalog import targets


class ConfigStoreTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = ConfigStore(self.root)
        self.target = self.root / ".gitconfig"
        self.state = self.root / ".dotport-backups"

    def test_discover_and_read_do_not_create_state(self):
        self.target.write_bytes(b"original")
        (self.root / ".bashrc").symlink_to(self.target)
        (self.root / ".config").symlink_to(self.root, target_is_directory=True)
        self.assertEqual(self.store.discover(), {"bash": (".bashrc",), "git": (".gitconfig",)})
        self.assertEqual(self.store.read(".gitconfig"), b"original")
        self.assertFalse(self.state.exists())

    def test_new_file_is_private_and_noop_creates_no_snapshot(self):
        self.assertIsNone(self.store.write(".gitconfig", b""))
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
        self.assertIsNone(self.store.write(".gitconfig", b""))
        self.assertEqual(list(self.state.iterdir()), [])

    def test_failed_restore_preserves_current_contents_and_previous_versions(self):
        self.target.write_bytes(b"\xffsaved\r\n")
        archived = self.store.backup(".gitconfig")
        self.target.write_bytes(b"current\r\n")
        review, content = self.store.preview_backup(".gitconfig", archived)
        self.assertEqual(content, b"\xffsaved\r\n")
        with patch.object(self.store, "_record", side_effect=OSError("backup unavailable")):
            with self.assertRaisesRegex(OSError, "backup unavailable"):
                self.store.restore(".gitconfig", archived, reviewed=review["revision"])
        self.assertEqual(self.target.read_bytes(), b"current\r\n")
        self.assertEqual([row["id"] for row in self.store.backups()], [archived])
        with patch("dotport.config.os.replace", side_effect=OSError("replacement unavailable")):
            with self.assertRaisesRegex(OSError, "replacement unavailable"):
                self.store.restore(".gitconfig", archived, reviewed=review["revision"])
        self.assertEqual(self.target.read_bytes(), b"current\r\n")
        undo, old = self.store.backups()
        self.assertEqual((undo["reason"], old["id"]), ("restore", archived))
        self.assertEqual(self.store.preview_backup(".gitconfig", undo["id"])[1], b"current\r\n")
        self.store.restore(".gitconfig", archived)
        self.assertEqual(self.target.read_bytes(), b"\xffsaved\r\n")

    def test_overwrite_restore_and_undo_restore(self):
        self.target.write_bytes(b"\xfforiginal")
        self.target.chmod(0o640)
        backup = self.store.write(".gitconfig", b"changed")
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.state / f"{backup}.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.store.read(".gitconfig"), b"changed")
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o640)
        self.target.chmod(0o600)
        undo = self.store.restore(".gitconfig", backup)
        self.assertEqual(self.target.read_bytes(), b"\xfforiginal")
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o640)
        self.assertIsNone(self.store.restore(".gitconfig", backup))
        self.store.restore(".gitconfig", undo)
        self.assertEqual(self.target.read_bytes(), b"changed")
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)

    def test_restore_missing_target_and_reject_wrong_target_or_corruption(self):
        self.target.write_bytes(b"original")
        backup = self.store.backup(".gitconfig")
        with self.assertRaises(ConfigError):
            self.store.restore(".vimrc", backup)
        self.target.unlink()
        self.assertIsNone(self.store.restore(".gitconfig", backup))
        snapshot = self.state / f"{backup}.json"
        record = json.loads(snapshot.read_bytes())
        record["sha256"] = "invalid"
        snapshot.write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaisesRegex(ConfigError, "damaged"):
            self.store.restore(".gitconfig", backup)
        self.assertEqual(self.target.read_bytes(), b"original")

    def test_refuse_unsafe_paths_and_file_types(self):
        self.target.write_bytes(b"original")
        (self.root / "symlink").symlink_to(self.target)
        (self.root / "parent").symlink_to(self.root, target_is_directory=True)
        os.mkfifo(self.root / "pipe")
        for path in ("../outside", str(self.target), ".dotport-backups/file",
                     "symlink", "parent/.gitconfig", "pipe"):
            with self.subTest(path=path), self.assertRaises((ConfigError, OSError)):
                self.store.write(path, b"changed")
        os.link(self.target, self.root / "hardlink")
        with self.assertRaises(ConfigError):
            self.store.write(".gitconfig", b"changed")
        self.assertEqual(self.target.read_bytes(), b"original")
        self.assertFalse(self.state.exists())

    def test_backup_error_leaves_original_untouched(self):
        self.target.write_bytes(b"original")
        self.state.mkdir()
        self.state.chmod(0o755)
        with self.assertRaisesRegex(ConfigError, "0700"):
            self.store.write(".gitconfig", b"changed")
        self.assertEqual(self.target.read_bytes(), b"original")

    def test_replacement_error_keeps_original_and_snapshot(self):
        self.target.write_bytes(b"original")
        replace = os.replace

        def fail_target(src, dst, **kwargs):
            if dst == ".gitconfig":
                raise OSError("simulated replacement failure")
            return replace(src, dst, **kwargs)

        with patch("dotport.config.os.replace", side_effect=fail_target):
            with self.assertRaisesRegex(OSError, "simulated"):
                self.store.write(".gitconfig", b"changed")
        self.assertEqual(self.target.read_bytes(), b"original")
        self.assertEqual(len(list(self.state.glob("*.json"))), 1)
        self.assertEqual(list(self.root.glob(".dotport-*.tmp")), [])

    def test_edit_after_backup_is_not_overwritten(self):
        self.target.write_bytes(b"original")
        snapshot = self.store._snapshot

        def save_and_edit(*args):
            backup = snapshot(*args)
            self.target.write_bytes(b"external edit")
            return backup

        with patch.object(self.store, "_snapshot", side_effect=save_and_edit):
            with self.assertRaisesRegex(ConfigError, "changed during"):
                self.store.write(".gitconfig", b"planned replacement")
        self.assertEqual(self.target.read_bytes(), b"external edit")

    def test_discovery_classifies_missing_broken_circular_and_unsupported(self):
        (self.root / ".aliases").symlink_to("nowhere")
        (self.root / ".bashrc").symlink_to(".bash_profile")
        (self.root / ".bash_profile").symlink_to(".bashrc")
        (self.root / ".vimrc").symlink_to(self.root, target_is_directory=True)
        (self.root / ".screenrc").symlink_to(".dotport-backups/private")
        self.assertEqual(self.store.status(".aliases"), "broken")
        self.assertEqual(self.store.status(".gitconfig"), "missing")
        self.assertEqual(self.store.status(".bashrc"), "circular")
        self.assertEqual(self.store.status(".vimrc"), "unsupported")
        self.assertEqual(self.store.status(".screenrc"), "unsupported")
        with self.assertRaisesRegex(ConfigError, "broken"):
            self.store.write(".aliases", b"do not create")
        self.assertEqual(os.readlink(self.root / ".aliases"), "nowhere")
        self.assertFalse((self.root / "nowhere").exists())
        self.assertFalse(self.state.exists())

    def test_linked_directory_and_file_are_preserved(self):
        real = self.root / "editor-config"
        real.mkdir()
        (real / "settings.json").write_bytes(b"settings")
        target = targets()["vscode"].path
        catalog_path = (self.root / target).parent
        catalog_path.parent.mkdir(parents=True)
        catalog_path.symlink_to(real, target_is_directory=True)
        self.assertEqual(self.store.read(target), b"settings")
        backup = self.store.write(target, b"updated")
        self.assertTrue(catalog_path.is_symlink())
        self.store.restore(target, backup)
        self.assertEqual((real / "settings.json").read_bytes(), b"settings")

    def test_external_link_needs_exact_approval_for_each_operation(self):
        with TemporaryDirectory() as external:
            destination = Path(external).resolve() / "settings"
            destination.write_bytes(b"original")
            link = self.root / ".gitconfig"
            link.symlink_to(destination)
            approved = str(destination)
            self.assertEqual(self.store.status(".gitconfig"), "approval-required")
            self.assertIsNone(self.store.inspect(".gitconfig")[1])
            with self.assertRaisesRegex(ConfigError, "approval"):
                self.store.read(".gitconfig", approved=str(destination.parent))
            with self.assertRaisesRegex(ConfigError, "approval"):
                self.store.backup(".gitconfig")
            details, data, version = self.store.inspect(".gitconfig", approved=approved)
            self.assertEqual((details["destination"], data), (approved, b"original"))
            backup = self.store.write(".gitconfig", b"updated", expected=version, approved=approved)
            self.assertEqual(self.store.backups()[0]["destination"], approved)
            self.assertEqual(destination.read_bytes(), b"updated")
            with self.assertRaisesRegex(ConfigError, "approval"):
                self.store.restore(".gitconfig", backup)
            destination.unlink()
            self.store.restore(".gitconfig", backup, approved=approved)
            self.assertEqual(os.readlink(link), approved)
            self.assertEqual(destination.read_bytes(), b"original")

    def test_link_retargeting_invalidates_revision_and_backup(self):
        link = self.root / ".aliases"
        one, two = self.root / "one", self.root / "two"
        for path in (one, two):
            path.write_bytes(b"same bytes")
        link.symlink_to(one)
        _, _, version = self.store.inspect(".aliases")
        backup = self.store.backup(".aliases")
        link.unlink()
        link.symlink_to(two)
        with self.assertRaisesRegex(ConfigError, "changed"):
            self.store.write(".aliases", b"unexpected", expected=version)
        with self.assertRaisesRegex(ConfigError, "destination"):
            self.store.restore(".aliases", backup)
        self.assertEqual(two.read_bytes(), b"same bytes")
        self.assertEqual(one.read_bytes(), b"same bytes")

    def test_link_retargeting_during_backup_aborts_save(self):
        link = self.root / ".aliases"
        one, two = self.root / "one", self.root / "two"
        one.write_bytes(b"one")
        two.write_bytes(b"two")
        link.symlink_to(one)
        snapshot = self.store._snapshot

        def backup_then_retarget(*args):
            result = snapshot(*args)
            link.unlink()
            link.symlink_to(two)
            return result

        with patch.object(self.store, "_snapshot", side_effect=backup_then_retarget):
            with self.assertRaisesRegex(ConfigError, "path changed"):
                self.store.write(".aliases", b"unexpected")
        self.assertEqual(one.read_bytes(), b"one")
        self.assertEqual(two.read_bytes(), b"two")

    def test_regular_backup_cannot_restore_through_new_link(self):
        self.target.write_bytes(b"regular")
        backup = self.store.backup(".gitconfig")
        real = self.root / "other"
        real.write_bytes(b"unchanged")
        self.target.unlink()
        self.target.symlink_to(real)
        with self.assertRaisesRegex(ConfigError, "destination"):
            self.store.restore(".gitconfig", backup)
        self.assertEqual(real.read_bytes(), b"unchanged")
        self.assertTrue(self.target.is_symlink())
