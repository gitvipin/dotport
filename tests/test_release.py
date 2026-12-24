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

    def request(self, route, data=None, headers=None):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=3)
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
