"""Fixture-only release workflows; no developer home is read or written."""

import contextlib
import base64
from concurrent.futures import ThreadPoolExecutor
import http.client
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from threading import Barrier
import unittest
from unittest.mock import patch

from dotport import ConfigError, ConfigStore
from dotport.app_logging import console_logging
from dotport import workflows as flow
from dotport import archive
from dotport.catalog import targets
from dotport.cli import main
from dotport.server import DotPortServer
from qa_fixtures import CONTENTS, legacy_backup, populate


CATALOG_GROUPS = {
    ("Shell", "Aliases"): {"alias": ".aliases", "alias-local": ".aliases_local"},
    ("Shell", "Bash"): {"bash": ".bashrc", "bash-profile": ".bash_profile"},
    ("Development tools", "Git"): {
        "git": ".gitconfig", "git-xdg": ".config/git/config", "git-local": ".gitconfig_local",
    },
    ("Development tools", "Vim"): {"vim": ".vimrc", "vim-dir": ".vim/vimrc"},
    ("Development tools", "Screen"): {"screen": ".screenrc"},
    ("Editors", "VS Code"): {"vscode": "settings.json", "vscode-keys": "keybindings.json"},
    ("AI tools", "Codex"): {"codex": ".codex/config.toml"},
    ("AI tools", "Claude Code"): {"claude": ".claude/settings.json"},
}


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = ConfigStore(self.root)

    def test_integrations_can_be_created_read_and_discovered(self):
        for key, item in targets().items():
            with self.subTest(target=key):
                self.assertEqual(flow.inspect(self.store, key)["status"], "missing")
                backup = flow.save(self.store, key, "# fixture\n", None)
                self.assertEqual(flow.inspect(self.store, key)["content"], "# fixture\n")
                self.assertIn(item.path, [p for paths in self.store.discover().values() for p in paths])
                self.assertEqual(self.store.backups()[0]["id"], backup)
        self.assertEqual(targets("darwin")["vscode"].path,
                         "Library/Application Support/Code/User/settings.json")
        self.assertEqual(targets("linux")["vscode"].path, ".config/Code/User/settings.json")

    def test_undo_creation_guards_changes_and_is_reversible(self):
        created = flow.save(self.store, "alias", "original", None)
        before = flow.inspect(self.store, "alias")
        with self.assertRaisesRegex(ConfigError, "changed"):
            flow.save(self.store, "alias", "stale", None)
        target = self.root / ".aliases"
        target.write_text("external", encoding="utf-8")
        with self.assertRaisesRegex(ConfigError, "refusing"):
            self.store.restore(".aliases", created)
        target.write_text(before["content"], encoding="utf-8")
        reverse = self.store.restore(".aliases", created)
        self.assertFalse(target.exists())
        self.assertIsNone(self.store.restore(".aliases", created))
        self.store.restore(".aliases", reverse)
        self.assertEqual(target.read_text(), "original")

    def test_transfer_preview_integrity_and_conflicts(self):
        flow.save(self.store, "alias", "alias ll='ls -l'\n", None)
        manifest = flow.export_bundle(self.store, ["alias"])
        with TemporaryDirectory() as folder:
            destination = ConfigStore(folder)
            preview = flow.preview(destination, manifest)
            self.assertEqual(preview[0]["action"], "create")
            self.assertEqual(list(Path(folder).iterdir()), [])
            flow.save(destination, "alias", "# before", None)
            with self.assertRaisesRegex(ConfigError, "plan changed"):
                flow.apply(destination, manifest, preview)
            preview = flow.preview(destination, manifest)
            self.assertEqual(preview[0]["action"], "replace")
            result = flow.apply(destination, manifest, preview)
            destination.restore(".aliases", result[0]["backup"])
            self.assertEqual(destination.read(".aliases"), b"# before")
            flow.apply(destination, manifest, flow.preview(destination, manifest))
            before = destination.backups()
            self.assertEqual(flow.apply(destination, manifest, flow.preview(destination, manifest))[0]["action"], "unchanged")
            self.assertEqual(before, destination.backups())
        manifest["configurations"]["alias"]["text"] = "corrupt"
        with self.assertRaisesRegex(ConfigError, "checksum"):
            flow.preview(self.store, manifest)

    def test_portability_excludes_credentials_and_paths(self):
        flow.save(self.store, "codex", 'api_key = "fixture-not-real"\n', None)
        with self.assertRaisesRegex(ConfigError, "Possible credential"):
            flow.export_bundle(self.store, ["codex"])
        with self.assertRaisesRegex(ConfigError, "Unknown configuration"):
            flow.export_bundle(self.store, [".codex/auth.json"])
        bad = {"format": "dotport", "version": 1, "configurations": {"../other": {}}}
        with self.assertRaisesRegex(ConfigError, "registration ID"):
            flow.preview(self.store, bad)

    def test_import_rejects_explicit_selection_of_blocked_symlink(self):
        flow.save(self.store, "alias", "# aliases", None)
        flow.save(self.store, "bash", "# bash", None)
        manifest = flow.export_bundle(self.store, ["alias", "bash"])
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".bashrc").symlink_to(self.root / ".bashrc")
            destination = ConfigStore(root)
            plan = flow.preview(destination, manifest)
            self.assertEqual([entry["action"] for entry in plan], ["create", "blocked"])
            with self.assertRaisesRegex(ConfigError, "blocked"):
                flow.apply(destination, manifest, plan, selected=["alias", "bash"])
            self.assertFalse((root / ".aliases").exists())

    def test_cli_and_editor_and_directory_bundle(self):
        def run(*args, expected=0):
            stdout = io.StringIO()
            stderr = io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                self.assertEqual(main(["--root", str(self.root), *args]), expected, stderr.getvalue())
            return stdout.getvalue()

        self.assertIn("[missing]", run("config", "alias"))
        self.assertEqual(run("view", "alias", expected=1), "")
        self.assertIn("Backup:", run("load", "alias"))
        self.assertIn("alias l=", run("view", "alias"))
        command = [sys.executable, "-c",
                   "from pathlib import Path; import sys; Path(sys.argv[1]).write_text('# updated\\n')"]
        environment = dict(os.environ, VISUAL=shlex.join(command), PYTHONDONTWRITEBYTECODE="1")
        result = subprocess.run([sys.executable, "-B", "-m", "dotport", "--root", str(self.root),
                                 "edit", "alias"], env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(run("view", "alias"), "# updated\n")
        backup = run("backup", "alias").strip()
        self.assertIn(backup, run("backups", "alias"))
        self.assertIn("Restored", run("restore", "alias", backup))
        bundle = self.root / "bundle"
        run("export", str(bundle), "alias")
        other = self.root / "other"
        other.mkdir()
        self.assertEqual(main(["--root", str(other), "import", str(bundle)]), 0)
        self.assertFalse((other / ".aliases").exists())
        self.assertEqual(main(["--root", str(other), "import", str(bundle), "--apply"]), 0)
        self.assertEqual((other / ".aliases").read_text(), "# updated\n")

    def test_cli_view_and_save_link(self):
        backing = self.root / "shared"
        backing.write_bytes(b"# one\n# two\n")
        link = self.root / ".aliases"
        link.symlink_to("shared")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(main(["--root", str(self.root), "view", "alias"]), 0)
        self.assertEqual(stdout.getvalue(), "# one\n# two\n")
        source = self.root / "input"
        source.write_text("# updated\n")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--root", str(self.root), "save", "alias", str(source)]), 0)
        self.assertTrue(link.is_symlink())
        self.assertEqual(backing.read_text(), "# updated\n")


class HTTPTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = ConfigStore(self.root)
        self.server = DotPortServer(self.store, 0)
        self.addCleanup(self.server.server_close)
        self.worker = Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.addCleanup(self.worker.join)
        self.addCleanup(self.server.shutdown)
        _, payload, _ = self.request("/api/status")
        self.headers = {"Origin": self.server.origin, "X-DotPort-CSRF": payload["csrf"],
                        "Content-Type": "application/json"}

    def request(self, route, data=None, headers=None, *, server=None):
        conn = http.client.HTTPConnection(*(server or self.server).server_address, timeout=3)
        try:
            conn.request("GET" if data is None else "POST", route,
                         None if data is None else json.dumps(data), headers or {})
            response = conn.getresponse()
            content = response.read()
            if response.headers.get_content_type() == "application/json":
                content = json.loads(content)
            return response.status, content, response.headers
        finally:
            conn.close()

    def test_settings_read_defaults_update_all_fields_and_persist_across_restart(self):
        code, defaults, _ = self.request("/api/settings")
        self.assertEqual(code, 200)
        self.assertEqual(defaults["preferences"], {
            "theme": "light", "editor_theme": "dark", "editor_engine": "codemirror",
            "syntax_highlighting": True, "log_level": "INFO", "file_logging": True,
            "max_bytes": "1048576", "backup_count": 3,
        })
        self.assertFalse((self.root / ".dotport").exists())
        updated = {
            "theme": "dark", "editor_theme": "light", "editor_engine": "native",
            "syntax_highlighting": False, "log_level": "ERROR", "file_logging": False,
            "max_bytes": "9007199254740993", "backup_count": 5,
        }
        code, saved, _ = self.request("/api/settings", {
            "expected": defaults["preferences"], "changes": updated,
        }, self.headers)
        self.assertEqual(code, 200)
        self.assertEqual(saved["preferences"], updated)
        self.assertTrue(saved["logging_restart_required"])
        self.assertEqual((saved["log_level"], saved["file_logging"], saved["backup_count"]), ("INFO", True, 3))
        _, rendered, _ = self.request("/")
        self.assertIn(b'data-theme="dark" data-editor-theme="light"', rendered)
        self.assertIn(b'data-editor-engine="native" data-syntax-highlighting="false"', rendered)
        with DotPortServer(self.store, 0) as restarted:
            thread = Thread(target=restarted.serve_forever, daemon=True)
            thread.start()
            try:
                code, settings, _ = self.request("/api/settings", server=restarted)
                self.assertEqual(code, 200)
                self.assertEqual(settings["preferences"], updated)
                self.assertEqual((settings["log_level"], settings["file_logging"],
                                  settings["max_bytes"], settings["backup_count"]),
                                 ("ERROR", False, 9007199254740993, 5))
                self.assertFalse(settings["logging_restart_required"])
            finally:
                restarted.shutdown()
                thread.join()

    def test_settings_authorization_validation_and_root_isolation(self):
        _, defaults, _ = self.request("/api/settings")
        original = b"[ui]\ntheme = light\n[other]\nuntouched = yes\n"
        state = self.root / ".dotport"
        state.mkdir(mode=0o700)
        ini = state / "config.ini"
        ini.write_bytes(original)
        patch_theme = {"changes": {"theme": "dark"}, "expected": {"theme": "light"}}
        for headers in ({}, {**self.headers, "Host": "example.invalid"},
                        {**self.headers, "Origin": "http://example.invalid"},
                        {**self.headers, "X-DotPort-CSRF": "wrong"}):
            self.assertEqual(self.request("/api/settings", patch_theme, headers)[0], 403)
        self.assertEqual(self.request("/api/settings", headers={"Origin": "http://example.invalid"})[0], 403)
        for key, value in (
            ("theme", "blue"), ("editor_theme", "DAY"), ("editor_engine", "not-an-engine"),
            ("syntax_highlighting", "true"), ("file_logging", 1), ("log_level", "TRACE"),
            ("max_bytes", "0"), ("max_bytes", "-1"), ("max_bytes", "1e3"), ("max_bytes", True),
            ("backup_count", 0), ("backup_count", 1001), ("backup_count", True), ("backup_count", 1.5),
            ("root", "/some/other/path"), ("files.custom", "unknown"),
        ):
            with self.subTest(key=key, value=value):
                request = {"changes": {key: value}, "expected": {key: defaults["preferences"].get(key)}}
                code, payload, _ = self.request("/api/settings", request, self.headers)
                self.assertEqual(code, 400)
                self.assertIn("must be" if key in defaults["preferences"] else "supported", payload["error"])
                self.assertEqual(ini.read_bytes(), original)
        for malformed in ({"theme": "dark"}, {**patch_theme, "path": str(ini)},
                          {"changes": {"theme": "dark"}, "expected": {}}):
            self.assertEqual(self.request("/api/settings", malformed, self.headers)[0], 400)
            self.assertEqual(ini.read_bytes(), original)
        with TemporaryDirectory() as other:
            other_state = Path(other) / ".dotport"
            other_state.mkdir(mode=0o700)
            decoy = other_state / "config.ini"
            decoy.write_bytes(b"[ui]\ntheme = light\n")
            self.assertEqual(self.request("/api/settings", patch_theme, self.headers)[0], 200)
            self.assertIn(b"theme = dark", ini.read_bytes())
            self.assertIn(b"untouched = yes", ini.read_bytes())
            self.assertEqual(decoy.read_bytes(), b"[ui]\ntheme = light\n")

    def test_settings_update_preserves_concurrent_cli_registration(self):
        barrier = Barrier(2)
        def register():
            barrier.wait()
            return subprocess.run([sys.executable, "-m", "dotport", "--root", str(self.root),
                                   "files", "add", "sample", "sample.ini", "--name", "CLI sample"],
                                  capture_output=True, text=True, check=True)
        with ThreadPoolExecutor(max_workers=1) as executor:
            registered = executor.submit(register)
            barrier.wait()
            code, _, _ = self.request("/api/settings", {"changes": {"theme": "dark"},
                                                       "expected": {"theme": "light"}}, self.headers)
            registered.result()
        self.assertEqual(code, 200)
        self.assertEqual(self.store.registry.active()["sample"].label, "CLI sample")
        self.assertEqual(self.request("/api/settings")[1]["preferences"]["theme"], "dark")

    def test_configuration_registration_routes_share_the_effective_registry(self):
        (self.root / ".zshrc").write_text("# fixture\n")
        (self.root / ".bashrc").touch(mode=0)
        self.addCleanup((self.root / ".bashrc").chmod, 0o600)

        def post(action, **data):
            return self.request("/api/registry/" + action, data, self.headers)[:2]

        def status():
            return self.request("/api/status")[1]

        before = status()
        self.assertEqual(next(item for item in before["targets"] if item["id"] == "bash")["status"],
                         "unreadable")
        self.assertIn("zsh", [item["id"] for item in before["candidates"] if item["status"] == "present"])
        self.assertNotIn("zsh", [item["id"] for item in before["targets"]])
        self.assertEqual(self.request("/api/config/zsh")[0], 400)
        self.assertEqual(self.request("/api/registry/manage", {"id": "zsh"})[0], 403)
        self.assertEqual(post("manage", id="zsh", path="../.zshrc")[0], 400)
        self.assertEqual(post("manage", id="zsh", path=".zshrc", category="Tools")[0], 200)
        self.assertEqual(post("manage", id="zsh", path=".zshrc")[0], 400)

        current = self.request("/api/config/zsh")[1]
        code, saved, _ = self.request("/api/save", {
            "id": "zsh", "content": "# edited fixture\n", "revision": current["revision"],
        }, self.headers)
        self.assertEqual(code, 200)
        self.assertTrue(saved["backup"])
        self.assertEqual(post("update", id="zsh", name="<b>Zsh</b>", syntax="text")[0], 200)
        self.assertEqual(post("enabled", id="zsh", enabled=False)[0], 200)
        self.assertEqual(self.request("/api/config/zsh")[0], 400)
        self.assertEqual((self.root / ".zshrc").read_text(), "# edited fixture\n")
        self.assertIn(saved["backup"], [record["id"] for record in self.request("/api/backups")[1]["backups"]])
        self.assertEqual(post("add", path="~/.zshrc")[0], 400)
        code, restored = post("manage", id="zsh", path=".zshrc", category="Shell")
        self.assertEqual(code, 200)
        self.assertEqual((restored["id"], restored["label"], restored["category"], restored["syntax"]),
                         ("zsh", "<b>Zsh</b>", "Tools", "text"))
        self.assertNotIn("zsh", [item["id"] for item in status()["candidates"]])

        self.store.registry.add("other-id", ".tmux.conf", name="My multiplexer")
        (self.root / ".tmux.conf").write_text("# fixture\n")
        self.store.registry.set_enabled("other-id", False)
        self.assertEqual(post("manage", id="tmux", path=".tmux.conf")[0], 400)
        self.assertEqual(post("manage", id="other-id", path=".tmux.conf")[1]["label"], "My multiplexer")
        code, added = post("add", path="~/.settings/options.toml", name="Example", syntax="toml")
        self.assertEqual(code, 200)
        key = added["id"]
        self.assertEqual(added["relative_path"], ".settings/options.toml")
        self.assertFalse((self.root / ".settings").exists())
        self.assertEqual(next(item["status"] for item in status()["targets"] if item["id"] == key), "missing")
        self.assertEqual(post("add", path=".settings//options.toml")[0], 400)
        self.store.registry.update(key, category="CLI override")
        self.assertEqual(post("update", id=key, name="Browser override")[0], 200)
        self.assertEqual(next(item["category"] for item in status()["targets"] if item["id"] == key),
                         "CLI override")
        (self.root / ".profile").touch()
        with ThreadPoolExecutor(max_workers=2) as workers:
            first = workers.submit(post, "manage", id="profile", path=".profile")
            second = workers.submit(post, "add", path="~/.profile")
            self.assertEqual(sorted([first.result()[0], second.result()[0]]), [200, 400])
        self.assertEqual([item["id"] for item in status()["targets"]
                          if item["relative_path"] == ".profile"], ["profile"])
        (self.root / "directory").mkdir()
        (self.root / "linked").symlink_to("/outside-root")
        for path in ("~/../other", "/absolute", ".ssh/id_rsa", "directory", "linked", "C:\\path"):
            with self.subTest(path=path):
                self.assertEqual(post("add", path=path)[0], 400)

    def test_http_diagnostics_omit_request_data_and_exception_messages(self):
        stderr = io.StringIO()
        secret = "synthetic-private-marker"
        headers = {**self.headers, "X-DotPort-CSRF": secret}
        with contextlib.redirect_stderr(stderr), console_logging("DEBUG"):
            with ThreadPoolExecutor(max_workers=4) as workers:
                requests = [workers.submit(self.request, "/api/save?token=" + secret,
                                           {"content": secret}, headers) for _ in range(8)]
                self.assertEqual([result.result()[0] for result in requests], [403] * 8)
            with patch("dotport.server.flow.inspect", side_effect=ValueError(secret)):
                self.assertEqual(self.request("/api/config/alias")[0], 400)
            with patch("dotport.server.flow.inspect", side_effect=RuntimeError(secret)):
                with self.assertRaises(http.client.RemoteDisconnected):
                    self.request("/api/config/alias")
        diagnostics = stderr.getvalue()
        self.assertEqual(diagnostics.count("WARNING dotport.server: Rejected HTTP write"), 8)
        self.assertIn("WARNING dotport.server: HTTP read failed (ValueError)", diagnostics)
        self.assertIn("ERROR dotport.server: HTTP request failed (RuntimeError)", diagnostics)
        self.assertNotIn(secret, diagnostics)
        self.assertNotIn(self.headers["X-DotPort-CSRF"], diagnostics)
        self.assertNotIn("Traceback", diagnostics)

    def test_browser_inventory_covers_the_existing_cli_catalog(self):
        populate(self.root)
        (self.root / ".gitconfig_local").unlink()
        (self.root / ".screenrc").unlink()
        (self.root / ".screenrc").mkdir()
        (self.root / ".vimrc").unlink()
        (self.root / ".vimrc").symlink_to("missing")
        code, payload, _ = self.request("/api/status")
        self.assertEqual(code, 200)
        self.assertEqual(len(payload["targets"]), 14)
        grouped = {}
        statuses = {}
        code_dir = ("Library/Application Support/Code/User" if sys.platform == "darwin"
                    else ".config/Code/User")
        for item in payload["targets"]:
            group = (item["browser_category"], item["tool"])
            path = Path(item["path"]).relative_to(self.root)
            grouped.setdefault(group, {})[item["id"]] = path.as_posix()
            statuses[item["id"]] = item["status"]
        expected = {**CATALOG_GROUPS, ("Editors", "VS Code"): {
            key: f"{code_dir}/{name}" for key, name in CATALOG_GROUPS["Editors", "VS Code"].items()
        }}
        self.assertEqual(grouped, expected)
        expected_statuses = dict.fromkeys(CONTENTS, "present")
        expected_statuses.update({"git-local": "missing", "screen": "unsupported", "vim": "broken"})
        self.assertEqual(statuses, expected_statuses)
        self.assertFalse((self.root / ".gitconfig_local").exists())
        self.assertTrue((self.root / ".vimrc").is_symlink())
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--root", str(self.root), "list"]), 0)
        self.assertCountEqual([line.split(": ", 1)[0] for line in output.getvalue().splitlines()],
                              expected_statuses.keys())

    def test_grouped_git_files_keep_separate_transfer_and_recovery_identities(self):
        populate(self.root)
        identifier = legacy_backup(self.root, "git-xdg")
        route = "/api/config/git-xdg"
        _, before, _ = self.request(route)
        self.assertEqual(before["content"], CONTENTS["git-xdg"])
        edit = {"id": "git-xdg", "revision": before["revision"], "content": "[core]\n editor = vim\n"}
        self.assertEqual(self.request("/api/save", edit, self.headers)[0], 200)
        self.assertEqual(self.request("/api/save", edit, self.headers)[0], 400)
        _, bundle, _ = self.request("/api/export", {"ids": ["git-xdg"]}, self.headers)
        self.assertEqual(self.request("/api/restore", {"id": "git", "backup": identifier}, self.headers)[0], 400)
        self.assertEqual(self.request("/api/restore", {"id": "git-xdg", "backup": identifier}, self.headers)[0], 200)
        self.assertEqual(self.request(route)[1]["content"], "# legacy fixture\n")
        _, preview, _ = self.request("/api/import/preview", {"bundle": bundle}, self.headers)
        self.assertEqual([item["id"] for item in preview["plan"]], ["git-xdg"])
        self.assertEqual(self.request("/api/import/apply", {"bundle": bundle, **preview}, self.headers)[0], 200)
        self.assertEqual(self.request(route)[1]["content"], edit["content"])
        self.assertEqual(self.request("/api/config/git")[1]["content"], CONTENTS["git"])
        self.assertEqual(self.request("/api/config/git-local")[1]["content"], CONTENTS["git-local"])

    def test_static_assets_and_local_request_checks(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        for route, marker in (("/", b"DotPort"), ("/style.css", b".sidebar"), ("/app.js", b"/api/save")):
            code, body, headers = self.request(route)
            self.assertEqual(code, 200)
            self.assertIn(marker, body)
            self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(self.request("/api/status", headers={"Host": "example.invalid"})[0], 403)
        self.assertEqual(self.request("/api/status", headers={"Origin": "https://example.invalid"})[0], 403)
        self.assertEqual(self.request("/api/config/../../.ssh/id_rsa")[0], 400)
        data = {"id": "alias", "revision": None, "content": "# safe"}
        for headers in (
            {},
            {**self.headers, "Origin": "https://example.invalid"},
            {**self.headers, "X-DotPort-CSRF": "wrong"},
        ):
            self.assertEqual(self.request("/api/save", data, headers)[0], 403)
        self.assertFalse((self.root / ".aliases").exists())

    def test_save_restore_and_bundle_routes(self):
        original = {"id": "alias", "revision": None, "content": "# first\n"}
        code, saved, _ = self.request("/api/save", original, self.headers)
        self.assertEqual(code, 200)
        self.assertEqual(self.request("/api/save", original, self.headers)[0], 400)
        _, snapshot, _ = self.request("/api/backup", {"id": "alias"}, self.headers)
        edited = {**original, "revision": saved["revision"], "content": "# second\n"}
        self.assertEqual(self.request("/api/save", edited, self.headers)[0], 200)
        _, history, _ = self.request("/api/backups")
        self.assertEqual(len(history["backups"]), 3)
        self.assertEqual(self.request("/api/restore", {"id": "alias", "backup": snapshot["backup"]}, self.headers)[0], 200)
        self.assertEqual(self.store.read(".aliases"), b"# first\n")
        _, bundle, _ = self.request("/api/export", {"ids": ["alias"]}, self.headers)
        self.assertEqual(self.request("/api/restore", {"id": "alias", "backup": saved["backup"]}, self.headers)[0], 200)
        self.assertFalse((self.root / ".aliases").exists())
        _, preview, _ = self.request("/api/import/preview", {"bundle": bundle}, self.headers)
        self.assertEqual(preview["plan"][0]["action"], "create")
        self.assertEqual(self.request("/api/import/apply", {"bundle": bundle, **preview}, self.headers)[0], 200)
        self.assertEqual(self.store.read(".aliases"), b"# first\n")

    def test_grouped_inventory_matches_cli_with_legacy_disabled_missing_and_orphaned_backups(self):
        legacy = legacy_backup(self.root)
        os.utime(self.root / ".dotport-backups" / f"{legacy}.json", (1, 1))
        self.store.registry.add("custom", "prefs.ini", name="Example preferences", category="Tools")
        self.store.write("prefs.ini", b"# synthetic\n")
        disabled = self.store.backup("prefs.ini")
        self.store.registry.set_enabled("custom", False)
        (self.root / "prefs.ini").unlink()
        (self.root / ".aliases").write_bytes(b"# current\r\n")
        newest = self.store.backup(".aliases")
        (self.root / "orphan.conf").write_bytes(b"# old\n")
        orphan = self.store.backup("orphan.conf")
        code, payload, _ = self.request("/api/backups")
        self.assertEqual(code, 200)
        rows = payload["backups"]
        self.assertEqual([item["id"] for item in rows], [orphan, newest, legacy, disabled])
        self.assertEqual(rows[1]["reason"], "manual")
        self.assertNotIn("reason", rows[2])
        self.assertEqual(rows[2]["time"], 1)
        self.assertEqual((rows[3]["label"], rows[3]["category"], rows[3]["registration_status"]),
                         ("Example preferences", "Tools", "disabled"))
        self.assertEqual(rows[0]["registration_status"], "unregistered")
        for filter_args, expected in (([], [orphan, newest, legacy, disabled]), (["custom"], [disabled])):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(main(["--root", str(self.root), "backups", *filter_args]), 0)
            self.assertEqual([line.split()[0] for line in output.getvalue().splitlines()], expected)
        code, preview, _ = self.request("/api/restore/preview", {"id": "custom", "backup": disabled}, self.headers)
        self.assertEqual(code, 200)
        self.assertEqual(preview["content"], "# synthetic\n")
        self.assertIsNone(preview["revision"])
        self.assertIn("Re-enable", preview["error"])
        self.assertEqual(self.request("/api/restore", {"id": "custom", "backup": disabled}, self.headers)[0], 400)

    def test_preview_restore_is_read_only_and_rejects_stale_or_wrong_version(self):
        initial = b"\xef\xbb\xbf# original  \r\n"
        path = self.root / ".aliases"
        path.write_bytes(initial)
        old = self.store.backup(".aliases")
        path.write_bytes(b"middle\r\n")
        middle = self.store.backup(".aliases")
        request = {"id": "alias", "backup": old}
        self.assertEqual(self.request("/api/restore/preview", request, {})[0], 403)
        code, review, _ = self.request("/api/restore/preview", request, self.headers)
        self.assertEqual(code, 200)
        self.assertEqual(review["content"].encode(), initial)
        self.assertEqual(review["destination"], str(path))
        self.assertTrue(review["exists"])
        self.assertEqual(path.read_bytes(), b"middle\r\n")
        self.assertEqual(len(self.store.backups()), 2)
        confirmed = {**request, "revision": review["revision"]}
        self.assertEqual(self.request("/api/restore", {**confirmed, "backup": middle}, self.headers)[0], 400)
        path.write_bytes(b"newest")
        self.assertEqual(self.request("/api/restore", confirmed, self.headers)[0], 400)
        self.assertEqual(path.read_bytes(), b"newest")
        self.assertEqual(len(self.store.backups()), 2)
        _, review, _ = self.request("/api/restore/preview", request, self.headers)
        code, result, _ = self.request("/api/restore", {**request, "revision": review["revision"]}, self.headers)
        self.assertEqual(code, 200)
        self.assertEqual(path.read_bytes(), initial)
        record, = [record for record in self.store.backups() if record["reason"] == "restore"]
        self.assertEqual(record["id"], result["backup"])
        self.assertEqual(self.store.preview_backup(".aliases", record["id"])[1], b"newest")
        self.assertEqual({row["id"] for row in self.store.backups()}, {old, middle, result["backup"]})

    def test_reviewed_restore_recreates_missing_parents_only_on_apply(self):
        path = self.root / ".config/git/config"
        self.store.write(".config/git/config", b"# archived\n", create_parents=True)
        backup = self.store.backup(".config/git/config")
        path.unlink()
        path.parent.rmdir()
        path.parent.parent.rmdir()
        request = {"id": "git-xdg", "backup": backup}
        code, review, _ = self.request("/api/restore/preview", request, self.headers)
        self.assertEqual(code, 200)
        self.assertFalse(review["exists"])
        self.assertFalse(path.parent.exists())
        code, result, _ = self.request("/api/restore", {**request, "revision": review["revision"]}, self.headers)
        self.assertEqual(code, 200)
        self.assertIsNone(result["backup"])
        self.assertEqual(path.read_bytes(), b"# archived\n")

    def test_template_and_editor_require_verified_backup_before_replacement(self):
        path = self.root / ".aliases"
        original = b"# existing editor text\r\n"
        path.write_bytes(original)
        data = {"id": "alias", "revision": flow.revision(original), "content": "# edited\n"}
        with patch.object(self.store, "_load_backup", side_effect=ConfigError("Backup verification failed")):
            for route in ("/api/save", "/api/template"):
                code, payload, _ = self.request(route, data, self.headers)
                self.assertEqual(code, 400)
                self.assertIn("Backup verification failed", payload["error"])
                self.assertEqual(path.read_bytes(), original)
        code, saved, _ = self.request("/api/template", data, self.headers)
        self.assertEqual(code, 200)
        backup = next(row for row in self.store.backups() if row["id"] == saved["backup"])
        self.assertEqual(backup["reason"], "template")
        self.assertEqual(self.store.preview_backup(".aliases", backup["id"])[1], original)

    def test_linked_backup_preview_requires_exact_approval_and_rejects_retargeting(self):
        with TemporaryDirectory() as external:
            old_path = Path(external) / "old"
            new_path = Path(external) / "new"
            old_path.write_bytes(b"# archive")
            new_path.write_bytes(b"# unchanged")
            link = self.root / ".aliases"
            link.symlink_to(old_path)
            backup = self.store.backup(".aliases", approved=str(old_path))
            old_path.write_bytes(b"# current")
            request = {"id": "alias", "backup": backup}
            _, review, _ = self.request("/api/restore/preview", request, self.headers)
            self.assertTrue(review["approval_required"])
            self.assertEqual(review["content"], "# archive")
            self.assertIsNone(review["revision"])
            approved = {**request, "approved_destination": str(old_path)}
            _, review, _ = self.request("/api/restore/preview", approved, self.headers)
            self.assertFalse(review["approval_required"])
            self.assertIsNotNone(review["revision"])
            link.unlink()
            link.symlink_to(new_path)
            self.assertEqual(self.request("/api/restore", {**approved, "revision": review["revision"]},
                                          self.headers)[0], 400)
            self.assertEqual(old_path.read_bytes(), b"# current")
            self.assertEqual(new_path.read_bytes(), b"# unchanged")

    def test_missing_configuration_opens_empty_and_can_create(self):
        route = "/api/config/vscode"
        status, opened, _ = self.request(route)
        self.assertEqual((status, opened["status"], opened["revision"], opened["content"]),
                         (200, "missing", None, ""))
        self.assertEqual(list(self.root.iterdir()), [])
        status, saved, _ = self.request("/api/save", {"id": "vscode", "revision": None, "content": ""},
                                        self.headers)
        self.assertEqual((status, saved["status"]), (200, "present"))
        self.assertTrue((self.root / flow.target(self.store, "vscode").path).is_file())

    def test_http_approval_and_linked_edit(self):
        with TemporaryDirectory() as external:
            destination = Path(external).resolve() / "settings"
            destination.write_text("# first\n# second\n")
            link = self.root / ".aliases"
            link.symlink_to(destination)
            status, metadata, _ = self.request("/api/config/alias")
            self.assertEqual((status, metadata["status"], metadata["destination"], metadata["content"]),
                             (200, "approval-required", str(destination), ""))
            approval = {"id": "alias", "approved_destination": str(destination)}
            self.assertEqual(self.request("/api/open", approval)[0], 403)
            status, opened, _ = self.request("/api/open", approval, self.headers)
            self.assertEqual((status, opened["status"], opened["content"]),
                             (200, "symlink", "# first\n# second\n"))
            edit = {**approval, "revision": opened["revision"], "content": "# updated\n"}
            self.assertEqual(self.request("/api/save", {**edit, "approved_destination": None}, self.headers)[0],
                             400)
            status, saved, _ = self.request("/api/save", edit, self.headers)
            self.assertEqual((status, saved["status"]), (200, "symlink"))
            self.assertTrue(saved["backup"])
            self.assertTrue(link.is_symlink())
            self.assertEqual(destination.read_text(), "# updated\n")
            self.assertEqual(self.request("/api/save", edit, self.headers)[0], 400)
            restore = {**approval, "backup": saved["backup"]}
            self.assertEqual(self.request("/api/restore", restore, self.headers)[0], 200)
            self.assertEqual(destination.read_text(), "# first\n# second\n")

    def test_broken_link_has_metadata_without_editor_content(self):
        (self.root / ".aliases").symlink_to("not-there")
        status, payload, _ = self.request("/api/config/alias")
        self.assertEqual((status, payload["status"], payload["content"], payload["revision"]),
                         (200, "broken", "", None))
        self.assertEqual(self.request("/api/save", {"id": "alias", "content": "", "revision": None},
                                      self.headers)[0], 400)

    def test_zip_download_upload_selection_and_stale_preview(self):
        flow.save(self.store, "alias", "# aliases\r\n", None)
        flow.save(self.store, "bash", "# shell\n", None)
        request = {"ids": ["alias", "bash"]}
        self.assertEqual(self.request("/api/export/zip", request, self.headers)[0], 400)
        code, review, _ = self.request("/api/export/review", request, self.headers)
        self.assertEqual(code, 200)
        self.assertEqual(review["items"][0]["content"], "# aliases\r\n")
        request["review"] = review["review"]
        code, packed, headers = self.request("/api/export/zip", request, self.headers)
        self.assertEqual(code, 200)
        self.assertEqual(headers.get_content_type(), "application/zip")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn("attachment", headers["Content-Disposition"])
        bundle = flow.decode_bundle(archive.unpack(packed))
        self.assertEqual(set(bundle["configurations"]), {"alias", "bash"})
        (self.root / ".aliases").write_text("# destination content")
        self.assertEqual(self.request("/api/export/zip", request, self.headers)[0], 400)

        upload = {"kind": "zip", "upload": base64.b64encode(packed).decode("ascii")}
        code, result, _ = self.request("/api/import/preview", upload, self.headers)
        self.assertEqual(code, 200)
        self.assertEqual([item["action"] for item in result["plan"]], ["replace", "unchanged"])
        (self.root / ".aliases").write_text("# changed since preview")
        payload = {**upload, **result, "selected": ["alias"]}
        self.assertEqual(self.request("/api/import/apply", payload, self.headers)[0], 400)
        _, result, _ = self.request("/api/import/preview", upload, self.headers)
        code, applied, _ = self.request("/api/import/apply", {**payload, **result}, self.headers)
        self.assertEqual(code, 200)
        self.assertEqual(len(applied["results"]), 1)
        self.assertTrue(applied["results"][0]["backup"])
        self.assertEqual((self.root / ".aliases").read_bytes(), b"# aliases\r\n")
        self.assertEqual(self.request("/api/import/preview", {**upload, "upload": "!"}, self.headers)[0], 400)
