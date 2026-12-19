import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


class ServiceTests(unittest.TestCase):
    def setUp(self):
        fixtures = TemporaryDirectory()
        self.addCleanup(fixtures.cleanup)
        self.root = Path(fixtures.name)
        self.addCleanup(self.cli, "stop")

    def cli(self, *args, code=0):
        result = subprocess.run([sys.executable, "-m", "dotport", "--root", str(self.root),
                                 "service", *args], capture_output=True, text=True, timeout=25)
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stdout, result.stderr

    def test_start_status_stop_and_duplicate(self):
        self.assertIn("not running", self.cli("status")[0])
        self.assertFalse((self.root / ".dotport").exists())
        started, _ = self.cli("start", "--port", "0")
        self.assertEqual(started, self.cli("status")[0])
        state = self.root / ".dotport" / "service.json"
        self.assertEqual(state.stat().st_mode & 0o777, 0o600)
        record = json.loads(state.read_text())
        with socket.create_connection(("127.0.0.1", record["control"]), timeout=2) as conn:
            conn.sendall(b"0" * 64 + b"\nstop\n" + b"0" * 64 + b"\n")
        conn = http.client.HTTPConnection("127.0.0.1", record["ui"], timeout=3)
        try:
            conn.request("GET", "/api/status")
            self.assertEqual(conn.getresponse().status, 200)
        finally:
            conn.close()
        self.assertIn("already running", self.cli("start", "--port", "0", code=1)[1])
        self.assertIn("stopped", self.cli("stop")[0])
        self.assertFalse(state.exists())
        self.assertIn("not running", self.cli("status")[0])

    def test_occupied_port_and_stale_record(self):
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            reserved.listen()
            _, error = self.cli("start", "--port", str(reserved.getsockname()[1]), code=1)
            self.assertIn("Could not bind", error)
        state = self.root / ".dotport" / "service.json"
        state.write_text('{"pid": 1}')
        os.chmod(state, 0o600)
        self.assertIn("not running", self.cli("status")[0])
        self.cli("start", "--port", "0")
        self.assertIn("is running", self.cli("status")[0])
