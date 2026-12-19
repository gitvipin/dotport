import contextlib
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dotport.cli import main
from dotport.diagnostics import PrivateLog


class DiagnosticsTests(unittest.TestCase):
    def test_opt_in_and_rotation_do_not_disclose_configuration(self):
        with TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()):
            root = Path(folder)
            (root / ".aliases").write_text("# private synthetic value")
            args = ["--root", folder]
            self.assertEqual(main([*args, "view", "alias"]), 0)
            self.assertFalse((root / ".dotport").exists())
            with patch.object(PrivateLog, "max_bytes", 160):
                for _ in range(5):
                    self.assertEqual(main([*args, "--log-file", "view", "alias"]), 0)
            logs = root / ".dotport" / "logs"
            self.assertEqual(logs.stat().st_mode & 0o777, 0o700)
            self.assertEqual({file.name for file in logs.iterdir()}, {"dotport.log", "dotport.log.1"})
            for file in logs.iterdir():
                self.assertEqual(file.stat().st_mode & 0o777, 0o600)
                logged = file.read_text()
                self.assertIn("INFO", logged)
                self.assertNotIn(folder, logged)
                self.assertNotIn("private synthetic value", logged)
