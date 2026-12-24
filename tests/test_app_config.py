"""Exercise application preferences using synthetic, isolated roots."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
import errno
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch

from dotport import ConfigError, ConfigStore
from dotport.app_config import AppConfig, load_app_config, update_app_preferences
from dotport.cli import main
_DEFAULT_INI = (b"[logging]\nlevel = INFO\nfile_logging = true\n"
                b"max_bytes = 1048576\nbackup_count = 3\n\n[ui]\ntheme = light\n\n[editor]\nengine = codemirror\ntheme = dark\nsyntax_highlighting = true\n\n")


class AppConfigTests(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name).resolve()
        self.path = self.root / ".dotport" / "config.ini"

    def write(self, data):
        self.path.parent.mkdir(mode=0o700, exist_ok=True)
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

    def test_settings_no_op_does_not_rewrite_or_initialize_the_ini(self):
        update_app_preferences(self.root, {"theme": "light"}, {"theme": "light"})
        self.assertFalse(self.path.exists())
        self.assertFalse(self.path.parent.exists())
        original = b"# Keep this comment\n[ui]\nTheme = light\n[other]\nMY_OPTION = 100%%\n"
        self.write(original)
        previous = self.path.stat()
        update_app_preferences(self.root, {"theme": "light"}, {"theme": "light"})
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.path.stat().st_ino, previous.st_ino)
        self.assertEqual(self.path.stat().st_mtime_ns, previous.st_mtime_ns)
        update_app_preferences(self.root, {"theme": "dark"}, {"theme": "light"})
        self.assertIn(b"MY_OPTION = 100%%", self.path.read_bytes())
        self.assertNotIn(b"Theme = light", self.path.read_bytes())
        self.assertEqual(load_app_config(self.root).theme, "dark")
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_settings_preserve_registry_and_default_option_inheritance(self):
        self.write(b"[DEFAULT]\nTheme = light\nmax_bytes = 7\n[ui]\nother = x\n"
                   b"[files.sample]\npath = sample.conf\nname = Synthetic\n")
        store = ConfigStore(self.root)
        original = store.registry.registrations()["sample"]
        result = update_app_preferences(self.root, {"theme": "dark", "max_bytes": "9007199254740993"},
                                        {"theme": "light", "max_bytes": "7"})
        self.assertEqual((result.theme, result.editor_theme, result.max_bytes), ("dark", "light", 9007199254740993))
        self.assertIn(b"Theme = light", self.path.read_bytes())
        self.assertEqual(store.registry.registrations()["sample"], original)
        self.assertEqual(load_app_config(self.root), result)

    def test_settings_reject_malformed_or_linked_ini_without_overwriting(self):
        for original in (b"not an INI\n", b"[ui]\ntheme = light\nTheme = dark\n",
                         b"[ui]\ntheme = \xff\n"):
            with self.subTest(original=original):
                self.write(original)
                with self.assertRaisesRegex(ConfigError, "malformed UTF-8 INI"):
                    update_app_preferences(self.root, {"theme": "dark"}, {"theme": "light"})
                self.assertEqual(self.path.read_bytes(), original)
        self.path.unlink()
        decoy = self.root / "unrelated.ini"
        decoy.write_bytes(b"[ui]\ntheme = light\n")
        self.path.symlink_to(decoy)
        with self.assertRaisesRegex(ConfigError, "regular configuration file"):
            update_app_preferences(self.root, {"theme": "dark"}, {"theme": "light"})
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(decoy.read_bytes(), b"[ui]\ntheme = light\n")

    def test_concurrent_settings_patches_merge_and_conflicts_are_not_published(self):
        load_app_config(self.root, initialize=True)
        barrier = Barrier(2)
        def update(key, value, expected):
            barrier.wait()
            return update_app_preferences(self.root, {key: value}, {key: expected})
        with ThreadPoolExecutor(max_workers=2) as executor:
            theme = executor.submit(update, "theme", "dark", "light")
            syntax = executor.submit(update, "syntax_highlighting", False, True)
            theme.result()
            syntax.result()
        config = load_app_config(self.root)
        self.assertEqual((config.theme, config.syntax_highlighting), ("dark", False))
        original = self.path.read_bytes()
        with self.assertRaisesRegex(ConfigError, "Editor theme changed on disk"):
            update_app_preferences(self.root, {"backup_count": 6, "editor_theme": "light"},
                                   {"backup_count": 3, "editor_theme": "light"})
        self.assertEqual(self.path.read_bytes(), original)

    def test_theme_validation_preserves_existing_ini(self):
        for setting, theme, warns in [
            (b"", "light", False),
            (b"[ui]\ntheme = dark\n", "dark", False),
            (b"[ui]\ntheme = unexpected\n", "light", True),
            (b"[ui]\ntheme = %(missing)s\n", "light", True),
        ]:
            with self.subTest(setting=setting):
                data = b"[logging]\nlevel = DEBUG\n" + setting
                self.write(data)
                config = load_app_config(self.root, initialize=True)
                self.assertEqual(config.theme, theme)
                self.assertEqual(config.log_level, "DEBUG")
                self.assertEqual(bool(config.warning), warns)
                if warns:
                    self.assertIn("using default light", config.warning)
                self.assertEqual(self.path.read_bytes(), data)

    def test_editor_theme_validation_and_independence(self):
        for setting, theme, warns in [
            (b"", "dark", False),
            (b"[editor]\ntheme = light\n", "light", False),
            (b"[editor]\ntheme = dark\n", "dark", False),
            (b"[editor]\ntheme = unexpected\n", "dark", True),
            (b"[editor]\ntheme = %(missing)s\n", "dark", True),
        ]:
            with self.subTest(setting=setting):
                data = b"[ui]\ntheme = light\n" + setting
                self.write(data)
                config = load_app_config(self.root, initialize=True)
                self.assertEqual(config.theme, "light")
                self.assertEqual(config.editor_theme, theme)
                self.assertEqual(bool(config.warning), warns)
                if warns:
                    self.assertIn("[editor] theme", config.warning)
                    self.assertIn("using default dark", config.warning)
                self.assertEqual(self.path.read_bytes(), data)

    def test_editor_engine_and_highlighting_preferences(self):
        for settings, engine, highlighting, warns in [
            (b"", "codemirror", True, False),
            (b"engine = native\n", "native", True, False),
            (b"engine = native\nsyntax_highlighting = false\n", "native", False, False),
            (b"engine = codemirror\nsyntax_highlighting = false\n", "codemirror", False, False),
            (b"engine = unexpected\nsyntax_highlighting = invalid\n", "codemirror", True, True),
        ]:
            with self.subTest(settings=settings):
                original = b"[editor]\n" + settings
                self.write(original)
                config = load_app_config(self.root, initialize=True)
                self.assertEqual((config.editor_engine, config.syntax_highlighting),
                                 (engine, highlighting))
                self.assertEqual(bool(config.warning), warns)
                if warns:
                    self.assertIn("[editor] engine must be codemirror or native", config.warning)
                    self.assertIn("[editor] syntax_highlighting must be true or false", config.warning)
                    self.assertNotIn("unexpected", config.warning)
                self.assertEqual(self.path.read_bytes(), original)

    def test_supported_levels(self):
        for level in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
            with self.subTest(level=level):
                self.write(f"[logging]\nlevel = {level.lower()}\n".encode())
                self.assertEqual(load_app_config(self.root), AppConfig(level))

    def test_first_run_initializes_custom_root_without_persisting_cli_override(self):
        home = self.root / "home"
        home.mkdir()
        with patch.dict(os.environ, {"HOME": str(home)}):
            self.assertEqual(self.invoke("--log-level", "CRITICAL", "discover")[:2], (0, ""))
        self.assertEqual(list(home.iterdir()), [])
        self.assertEqual(self.path.read_bytes(), _DEFAULT_INI)
        self.assertEqual(self.path.parent.stat().st_mode & 0o077, 0)
        self.assertEqual(self.path.stat().st_mode & 0o077, 0)

    def test_repeated_execution_keeps_initialized_file(self):
        self.assertEqual(self.invoke("discover")[0], 0)
        before = self.path.stat()
        original = self.path.read_bytes()
        self.assertEqual(self.invoke("discover")[0], 0)
        after = self.path.stat()
        self.assertEqual((after.st_ino, after.st_mtime_ns), (before.st_ino, before.st_mtime_ns))
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.path.parent.glob("*.ini")), [self.path])

    def test_concurrent_first_runs_publish_one_complete_file(self):
        start = Barrier(6)
        env = dict(os.environ, HOME=str(self.root),
                   PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))

        def run():
            start.wait(timeout=10)
            return subprocess.run([sys.executable, "-m", "dotport", "--root",
                                   str(self.root), "discover"],
                                  cwd=self.root, env=env, capture_output=True, timeout=10, umask=0o022)

        with ThreadPoolExecutor(max_workers=6) as workers:
            for result in workers.map(lambda _: run(), range(6)):
                self.assertEqual((result.returncode, result.stdout), (0, b""))
                self.assertNotIn(b"config.ini:", result.stderr)
                self.assertIn(b"INFO dotport.cli: DotPort started", result.stderr)
        self.assertEqual(list(self.path.parent.glob("*.ini")), [self.path])
        self.assertEqual(self.path.read_bytes(), _DEFAULT_INI)

    def test_concurrent_external_creation_takes_precedence(self):
        original_link = os.link
        data = b"; preserve a file written during initialization\n[logging]\nlevel = DEBUG\n"

        def publish_after_user_write(*args, **kwargs):
            self.path.write_bytes(data)
            return original_link(*args, **kwargs)

        with patch("dotport.app_config.os.link", side_effect=publish_after_user_write):
            code, out, err = self.invoke("discover")
        self.assertEqual((code, out), (0, ""))
        self.assertNotIn("config.ini:", err)
        self.assertIn("DEBUG dotport.workflows: Inspected", err)
        self.assertEqual(self.path.read_bytes(), data)
        self.assertEqual(list(self.path.parent.glob("*.ini")), [self.path])

    def test_initialization_failure_warns_and_cleans_up(self):
        with patch("dotport.app_config.os.link", side_effect=PermissionError(errno.EACCES, "Permission denied")):
            code, out, err = self.invoke("discover")
        self.assertEqual((code, out), (0, ""))
        self.assertIn("cannot initialize configuration (Permission denied)", err)
        self.assertIn("INFO dotport.cli: DotPort started", err)
        self.assertEqual(list(self.path.parent.iterdir()), [])
        self.assertEqual(self.invoke("discover")[0], 0)
        self.assertTrue(self.path.is_file())

    def test_initialization_does_not_create_missing_root_or_follow_links(self):
        missing = self.root / "missing"
        self.assertIsNotNone(load_app_config(missing, initialize=True).warning)
        self.assertFalse(missing.exists())
        other = self.root / "other"
        other.mkdir()
        self.path.parent.symlink_to(other, target_is_directory=True)
        self.assertIsNotNone(load_app_config(self.root, initialize=True).warning)
        self.assertEqual(list(other.iterdir()), [])
        self.path.parent.unlink()
        self.path.parent.mkdir()
        self.path.symlink_to(other / "config.ini")
        self.assertIsNotNone(load_app_config(self.root, initialize=True).warning)
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(list(other.iterdir()), [])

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
                self.assertEqual(err.count("dotport: warning: .dotport/config.ini:"), 1)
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
        self.assertEqual(self.invoke("--log-level", "CRITICAL", "discover")[:2], (0, ""))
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
