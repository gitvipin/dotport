"""Exercise application preferences using synthetic, isolated roots."""

from contextlib import redirect_stderr, redirect_stdout
import errno
from io import StringIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dotport.app_config import AppConfig, load_app_config
from dotport.cli import main


class AppConfigTests(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name).resolve()
        self.path = self.root / ".dotport" / "config.ini"

    def write(self, data):
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_bytes(data)

    def invoke(self, *args):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["--root", str(self.root), *args])
        return code, out.getvalue(), err.getvalue()

    def test_missing_file_and_default(self):
        self.assertEqual(load_app_config(self.root), AppConfig("INFO"))
        self.assertEqual(list(self.root.iterdir()), [])
        self.path.parent.mkdir()
        self.assertEqual(load_app_config(self.root), AppConfig("INFO"))
        self.assertEqual(list(self.path.parent.iterdir()), [])
        self.write(b"[logging]\n")
        self.assertEqual(load_app_config(self.root), AppConfig("INFO"))

    def test_supported_levels(self):
        for level in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            with self.subTest(level=level):
                self.write(f"[logging]\nlevel = {level.lower()}\n".encode())
                self.assertEqual(load_app_config(self.root), AppConfig(level))

    def test_ini_semantics(self):
        cases = (
            (b"[DEFAULT]\nLEVEL: warning\n", "WARNING"),
            (b"[DEFAULT]\nLEVEL: warning\n[logging]\n", "WARNING"),
            (b"[DEFAULT]\nbase: error\nlevel: warning\n[logging]\nLevel = %(BASE)s\n", "ERROR"),
            (b"[Logging]\nlevel = warning\n", "INFO"),
        )
        for data, expected in cases:
            with self.subTest(data=data):
                self.write(data)
                self.assertEqual(load_app_config(self.root), AppConfig(expected))

    def test_invalid_configuration_is_not_changed_or_echoed(self):
        cases = (
            (b"[logging]\nlevel = synthetic-secret\n", "level must be one of"),
            (b"synthetic-secret\n", "MissingSectionHeaderError"),
            (b"[logging]\nLevel = DEBUG\nlevel = ERROR\n", "DuplicateOptionError"),
            (b"[logging]\nlevel = %(synthetic-secret)s\n", "InterpolationMissingOptionError"),
            (b"[logging]\nlevel = \xff\n", "UTF-8"),
        )
        for data, expected in cases:
            with self.subTest(expected=expected):
                self.write(data)
                self.assertEqual(load_app_config(self.root).log_level, "INFO")
                code, out, err = self.invoke("discover")
                self.assertEqual((code, out), (0, ""))
                self.assertEqual(err.count("dotport: warning:"), 1)
                self.assertIn(expected, err)
                self.assertLess(err.index("using default INFO"), err.index("DotPort started"))
                self.assertNotIn("synthetic-secret", err)
                self.assertEqual(self.path.read_bytes(), data)

    def test_unreadable_configuration(self):
        self.write(b"[logging]\nlevel = DEBUG\n")
        original_open = os.open

        def deny_config(path, flags, **kwargs):
            if path == "config.ini":
                raise PermissionError(errno.EACCES, "Permission denied")
            return original_open(path, flags, **kwargs)

        with patch("dotport.app_config.os.open", side_effect=deny_config):
            config = load_app_config(self.root)
        self.assertEqual(config.log_level, "INFO")
        self.assertIn("Permission denied", config.warning)

    def test_roots_are_independent(self):
        self.write(b"[logging]\nlevel = DEBUG\n")
        other = self.root / "other"
        other.mkdir()
        with patch.dict(os.environ, {"HOME": str(self.root)}):
            self.assertEqual(load_app_config(), AppConfig("DEBUG"))
            self.assertEqual(load_app_config(other), AppConfig("INFO"))
            self.assertEqual(list(other.iterdir()), [])

    def test_linked_roots_directories_and_files_are_rejected(self):
        self.write(b"[logging]\nlevel = CRITICAL\n")
        linked_root = self.root / "linked-root"
        linked_root.symlink_to(self.root, target_is_directory=True)
        self.assert_unsafe(linked_root)
        alternate = self.root / "alternate"
        alternate.mkdir()
        (alternate / ".dotport").symlink_to(self.path.parent, target_is_directory=True)
        self.assert_unsafe(alternate)
        (alternate / ".dotport").unlink()
        (alternate / ".dotport").mkdir()
        candidate = alternate / ".dotport" / self.path.name
        for target in (self.path, alternate / "missing"):
            candidate.symlink_to(target)
            self.assert_unsafe(alternate)
            candidate.unlink()
        os.link(self.path, candidate)
        self.assert_unsafe(alternate)
        candidate.unlink()
        os.mkfifo(candidate)
        self.assert_unsafe(alternate)

    def assert_unsafe(self, root):
        config = load_app_config(root)
        self.assertEqual(config.log_level, "INFO")
        self.assertIsNotNone(config.warning)

    def test_cli_precedence_and_preservation(self):
        data = b"; keep the formatting\r\n[DEFAULT]\r\nLevel: DEBUG\r\n"
        self.write(data)
        before = self.path.stat()
        code, out, err = self.invoke("discover")
        self.assertEqual((code, out), (0, ""))
        self.assertIn("DEBUG dotport.workflows: Inspected", err)
        code, out, err = self.invoke("--log-level", "INFO", "discover")
        self.assertEqual((code, out), (0, ""))
        self.assertIn("INFO dotport.cli: DotPort started", err)
        self.assertNotIn("DEBUG", err)
        self.assertEqual(self.invoke("--log-level", "CRITICAL", "discover"), (0, "", ""))
        self.assertEqual(self.path.read_bytes(), data)
        after = self.path.stat()
        self.assertEqual((after.st_ino, after.st_mtime_ns, after.st_mode),
                         (before.st_ino, before.st_mtime_ns, before.st_mode))

    def test_invalid_configuration_warns_even_with_quiet_override(self):
        self.write(b"[logging]\nlevel = invalid\n")
        code, out, err = self.invoke("--log-level", "CRITICAL", "discover")
        self.assertEqual((code, out), (0, ""))
        self.assertIn("dotport: warning:", err)
        self.assertNotIn("DotPort started", err)
