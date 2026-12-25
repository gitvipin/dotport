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
            cwd=self.root, env=self.env, capture_output=True, timeout=10, umask=0o022,
        )

    def console_lines(self, result):
        lines = result.stderr.splitlines()
        if not sys.platform.startswith("linux"):
            return [line for line in lines if b"requires Linux directory-descriptor paths" not in line]
        return lines

    def test_default_console_preserves_exact_view_output(self):
        contents = b"# synthetic sensitive contents\r\n"
        (self.root / ".aliases").write_bytes(contents)
        result = self.dotport("view", "alias")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, contents)
        self.assertEqual(self.console_lines(result), [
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
        self.assertEqual(self.console_lines(quiet), [])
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


@unittest.skipUnless(sys.platform.startswith("linux"), "requires Linux descriptor paths")
class PersistentLoggingTests(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name).resolve()
        self.directory = self.root / ".dotport"
        self.config = self.directory / "config.ini"
        self.log = self.directory / "dotport.log"
        self.lock = self.directory / "dotport.log.lock"
        self.env = dict(os.environ, HOME=str(self.root),
                        PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))

    def command(self, *args, root=None):
        return [sys.executable, "-m", "dotport", "--root", str(root or self.root), *args]

    def run_dotport(self, *args, root=None, umask=0o022):
        result = subprocess.run(self.command(*args, root=root), cwd=self.root, env=self.env,
                                capture_output=True, timeout=10, umask=umask)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def configure(self, settings):
        self.directory.mkdir(mode=0o700, exist_ok=True)
        self.config.write_text("[logging]\n" + settings, encoding="utf-8")

    def test_default_append_timestamp_privacy_and_isolation(self):
        contents = b"# synthetic-access-token=never-log-this\r\n"
        (self.root / ".aliases").write_bytes(contents)
        first = self.run_dotport("view", "alias")
        self.assertEqual(first.stdout, contents)
        previous = self.log.read_bytes()
        self.assertRegex(previous, rb"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3} INFO dotport\.cli:")
        self.assertNotIn(b"never-log-this", previous + first.stderr)
        config = self.config.read_bytes()
        second = self.run_dotport("view", "alias")
        self.assertEqual(second.stdout, first.stdout)
        self.assertEqual(second.stderr, first.stderr)
        current = self.log.read_bytes()
        self.assertTrue(current.startswith(previous))
        self.assertEqual(current.count(b"DotPort started: view"), 2)
        self.assertEqual(self.directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.lock.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.log.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.config.read_bytes(), config)
        other = self.root / "other"
        other.mkdir()
        self.run_dotport("discover", root=other)
        self.assertIn(b"DotPort started: discover", (other / ".dotport/dotport.log").read_bytes())
        self.assertEqual(self.log.read_bytes(), current)

    def test_disabled_and_legacy_preferences_are_not_rewritten(self):
        self.configure("file_logging = false\n")
        original = self.config.read_bytes()
        self.assertIn(b"DotPort started", self.run_dotport("discover").stderr)
        self.assertEqual(set(self.directory.iterdir()), {self.config})
        self.assertEqual(self.config.read_bytes(), original)
        self.configure("level = WARNING\n")
        original = self.config.read_bytes()
        self.assertEqual(self.run_dotport("discover").stderr, b"")
        self.assertEqual(self.log.read_bytes(), b"")
        self.run_dotport("--log-level", "INFO", "discover")
        self.assertIn(b"DotPort started", self.log.read_bytes())
        self.assertEqual(self.config.read_bytes(), original)

    def test_rotation_and_retention_permissions(self):
        self.configure("max_bytes = 150\nbackup_count = 2\n")
        for _ in range(4):
            self.run_dotport("discover")
        files = sorted(self.directory.glob("dotport.log*"))
        self.assertEqual([path.name for path in files],
                         ["dotport.log", "dotport.log.1", "dotport.log.2", "dotport.log.lock"])
        for path in files[:-1]:
            self.assertEqual(path.stat().st_mode & 0o777, 0o644)
            self.assertRegex(path.read_bytes(), rb"^\d{4}-\d{2}-\d{2} .* DotPort (started|stopped)")

    def test_invalid_settings_are_safe_and_do_not_echo_values(self):
        for setting in ("file_logging", "max_bytes", "backup_count"):
            with self.subTest(setting=setting):
                self.configure(f"{setting} = synthetic-secret\n")
                original = self.config.read_bytes()
                result = self.run_dotport("discover")
                self.assertIn(setting.encode(), result.stderr)
                self.assertNotIn(b"synthetic-secret", result.stderr)
                self.assertEqual(self.config.read_bytes(), original)
                if setting == "file_logging":
                    self.assertFalse(self.log.exists())
                else:
                    self.assertNotIn(b"synthetic-secret", self.log.read_bytes())

    def test_unsafe_directory_and_creation_mask_fall_back(self):
        self.configure("level = INFO\n")
        for mode in (0o755, 0o770, 0o000):
            with self.subTest(mode=mode):
                self.directory.chmod(mode)
                try:
                    result = self.run_dotport("discover")
                    self.assertIn(b"warning:", result.stderr)
                    self.assertIn(b"DotPort started", result.stderr)
                finally:
                    self.directory.chmod(0o700)
                self.assertFalse(self.lock.exists())
                self.assertFalse(self.log.exists())
        result = self.run_dotport("discover", umask=0o002)
        self.assertIn(b"cannot ensure rotated logs", result.stderr)
        self.assertFalse(self.log.exists())
        self.assertFalse(self.lock.exists())

    def test_symlinked_application_directory_is_not_used(self):
        outside = self.root / "outside"
        outside.mkdir(mode=0o700)
        self.directory.symlink_to(outside, target_is_directory=True)
        self.assertIn(b"warning:", self.run_dotport("discover").stderr)
        self.assertEqual(list(outside.iterdir()), [])

    def test_unsafe_active_lock_and_rotation_entries_are_preserved(self):
        self.configure("max_bytes = 100\nbackup_count = 2\n")
        outside = self.root / "unrelated"
        outside.write_bytes(b"unrelated")
        outside.chmod(0o600)
        for candidate in (self.lock, self.log, self.log.with_suffix(".log.2")):
            kinds = ("symlink", "hardlink", "fifo", "writable", "directory")
            if candidate != self.lock:
                kinds += ("unrelated",)
            for kind in kinds:
                with self.subTest(candidate=candidate.name, kind=kind):
                    if kind == "symlink":
                        candidate.symlink_to(outside)
                    elif kind == "hardlink":
                        os.link(outside, candidate)
                    elif kind == "fifo":
                        os.mkfifo(candidate)
                    elif kind == "directory":
                        candidate.mkdir()
                    else:
                        candidate.write_text("unrelated")
                        candidate.chmod(0o666 if kind == "writable" else 0o600)
                    before = candidate.lstat()
                    result = self.run_dotport("discover")
                    self.assertIn(b"persistent logging unavailable", result.stderr)
                    self.assertIn(b"DotPort started", result.stderr)
                    after = candidate.lstat()
                    self.assertEqual((after.st_ino, after.st_mode, after.st_mtime_ns),
                                     (before.st_ino, before.st_mode, before.st_mtime_ns))
                    self.assertEqual(outside.read_bytes(), b"unrelated")
                    if kind == "directory":
                        candidate.rmdir()
                    else:
                        candidate.unlink()

    def test_contention_and_recovery_after_normal_exit_and_kill(self):
        import select

        # The editor pipe serves as a handshake after a real CLI process has
        # logged its startup. Hold it while a second CLI runs on the same root.
        (self.root / ".aliases").write_text("# fixture\n")
        editor = self.root / "editor"
        editor.write_text("#!/bin/sh\nprintf 'editor ready\\n'\nread answer\n")
        editor.chmod(0o700)
        for terminate in (False, True):
            with self.subTest(terminate=terminate):
                with subprocess.Popen(
                    self.command("edit", "alias"), cwd=self.root,
                    env=dict(self.env, VISUAL=str(editor)), umask=0o022,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                ) as owner:
                    try:
                        self.assertTrue(select.select([owner.stdout], [], [], 10)[0])
                        self.assertEqual(owner.stdout.readline(), b"editor ready\n")
                        before = self.log.read_bytes()
                        lock_inode = self.lock.stat().st_ino
                        contender = self.run_dotport("discover")
                        self.assertIn(b"DotPort started: discover", contender.stderr)
                        self.assertIn(b"another DotPort process holds the writer lock", contender.stderr)
                        self.assertEqual(self.log.read_bytes(), before)
                        if terminate:
                            owner.kill()
                        _, err = owner.communicate(input=None if terminate else b"done\n", timeout=10)
                        self.assertEqual(owner.returncode == 0, not terminate, err)
                    finally:
                        if owner.poll() is None:
                            owner.kill()
                    self.run_dotport("discover")
                    self.assertEqual(self.lock.stat().st_ino, lock_inode)
                    self.assertIn(b"DotPort started: discover", self.log.read_bytes()[len(before):])
