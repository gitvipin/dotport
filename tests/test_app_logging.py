"""Tests for DotPort's console policy with the published Pali dependency."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import logging
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dotport.app_logging import console_logging
from dotport.cli import main


class ConsoleLoggingTests(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name).resolve()
        self.env = dict(os.environ, HOME=str(self.root), XDG_CONFIG_HOME=str(self.root),
                        PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))

    def dotport(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "dotport", "--root", str(self.root), *args],
            cwd=self.root, env=self.env, capture_output=True, timeout=10,
        )

    def test_default_console_preserves_exact_view_output(self):
        contents = b"# synthetic sensitive contents\r\n"
        (self.root / ".aliases").write_bytes(contents)
        result = self.dotport("view", "alias")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, contents)
        self.assertEqual(result.stderr.splitlines(), [
            b"INFO dotport.cli: DotPort started: view",
            b"INFO dotport.cli: DotPort stopped: view",
        ])
        self.assertEqual({path.name for path in self.root.iterdir()}, {".aliases", ".dotport"})

    def test_level_filtering_and_invalid_level(self):
        invalid = self.dotport("--log-level", "invalid", "discover")
        self.assertEqual(invalid.returncode, 2)
        self.assertEqual(invalid.stdout, b"")
        self.assertIn(b"invalid choice", invalid.stderr)
        self.assertNotIn(b"DotPort started", invalid.stderr)
        self.assertEqual(list(self.root.iterdir()), [])

        default = self.dotport("discover")
        debug = self.dotport("--log-level", "debug", "discover")
        quiet = self.dotport("--log-level", "WARNING", "discover")
        self.assertEqual([default.returncode, debug.returncode, quiet.returncode], [0, 0, 0])
        self.assertEqual(default.stdout, debug.stdout)
        self.assertEqual(default.stdout, quiet.stdout)
        self.assertNotIn(b"DEBUG", default.stderr)
        self.assertIn(b"DEBUG dotport.workflows: Inspected", debug.stderr)
        self.assertEqual(quiet.stderr, b"")
        self.assertEqual(list(self.root.iterdir()), [self.root / ".dotport"])

    def test_import_only_does_not_configure_logging_or_create_files(self):
        result = subprocess.run([sys.executable, "-c", """
import logging
from unittest.mock import patch
with patch("pali.ConfigManager", side_effect=AssertionError("initialized on import")):
    import dotport.app_config
import dotport.cli
import dotport.server
for name in ("", "dotport", "dotport.cli", "dotport.server"):
    assert not logging.getLogger(name).handlers
assert logging.getLogger("dotport").level == logging.NOTSET
"""], cwd=self.root, env=self.env, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout + result.stderr, b"")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_help_and_version_do_not_initialize_configuration_or_create_files(self):
        for args in (("--help",), ("ui", "--help"), ("--version",)):
            with self.subTest(args=args):
                result = self.dotport(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(result.stdout)
                self.assertEqual(result.stderr, b"")
                self.assertEqual(list(self.root.iterdir()), [])
                with patch("dotport.cli.load_app_config") as load, redirect_stdout(StringIO()):
                    with self.assertRaises(SystemExit) as exited:
                        main(["--root", str(self.root), *args])
                    self.assertEqual(exited.exception.code, 0)
                    load.assert_not_called()

    def test_repeated_sessions_and_cleanup_after_exception(self):
        parent = logging.getLogger("dotport")
        before = (parent.handlers[:], parent.level, parent.propagate)
        unrelated = logging.getLogger()
        root_handlers = unrelated.handlers[:]
        child = logging.getLogger("dotport.test")
        for _ in range(2):
            stderr = StringIO()
            with redirect_stderr(stderr), self.assertRaisesRegex(RuntimeError, "test exception"):
                with console_logging():
                    self.assertEqual(len(parent.handlers), len(before[0]) + 1)
                    child.info("one message")
                    raise RuntimeError("test exception")
            self.assertEqual(stderr.getvalue(), "INFO dotport.test: one message\n")
            self.assertEqual((parent.handlers, parent.level, parent.propagate), before)
            self.assertEqual(unrelated.handlers, root_handlers)

    def test_legacy_cli_error_and_safe_unexpected_exception(self):
        result = self.dotport("--log-level", "ERROR", "view", "alias")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"ERROR dotport.cli: view failed (ConfigError)", result.stderr)
        self.assertIn(b"dotport: Configuration is missing;", result.stderr)
        err, out = StringIO(), StringIO()
        with redirect_stderr(err), redirect_stdout(out):
            with patch("dotport.cli.ConfigStore", side_effect=RuntimeError("synthetic-secret")):
                self.assertEqual(main(["--root", str(self.root), "discover"]), 1)
        self.assertIn("discover failed (RuntimeError)", err.getvalue())
        self.assertNotIn("synthetic-secret", err.getvalue())
        self.assertEqual(out.getvalue(), "")
