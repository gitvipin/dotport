"""Portable archives and isolated A-to-B migrations with synthetic settings."""

from io import BytesIO
import json
from pathlib import Path
import stat
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZIP_BZIP2, ZIP_DEFLATED, ZipFile, ZipInfo

from dotport import ConfigError, ConfigStore
from dotport import archive, workflows as flow


class PortabilityTests(unittest.TestCase):
    def setUp(self):
        fixtures = TemporaryDirectory()
        self.addCleanup(fixtures.cleanup)
        self.root = Path(fixtures.name).resolve()
        self.source = self.root / "machine-a"
        self.destination = self.root / "machine-b"
        self.outside = self.root / "outside"
        for root in (self.source, self.destination, self.outside):
            root.mkdir()
        self.a = ConfigStore(self.source)
        self.b = ConfigStore(self.destination)
        self.zip = self.root / "environment.zip"

    def cli(self, root, *args, code=0):
        result = subprocess.run(
            [sys.executable, "-m", "dotport", "--root", str(root), *map(str, args)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stdout, result.stderr

    def test_cli_cross_root_zip_migration_and_recovery(self):
        alias = b"# demo\r\nalias ll='ls -l'\r\n# unchanged line endings\r"
        (self.source / ".aliases").write_bytes(alias)
        (self.source / ".bashrc").write_bytes(b"# source shell\n")
        (self.source / ".vimrc").write_bytes(b"# not selected\n")
        (self.destination / ".aliases").write_bytes(b"# original\n")
        (self.destination / ".screenrc").write_bytes(b"# unrelated\n")

        self.cli(self.source, "export", self.zip, "alias", "bash", "--review-only")
        self.assertFalse(self.zip.exists())
        self.cli(self.source, "export", self.zip, "alias", "bash")
        original = self.zip.read_bytes()
        self.cli(self.source, "export", self.zip, "alias", code=1)
        self.assertEqual(self.zip.read_bytes(), original)
        with ZipFile(self.zip) as packed:
            self.assertEqual(packed.namelist(), ["manifest.json", "files/.aliases", "files/.bashrc"])
            manifest = packed.read("manifest.json")
            self.assertEqual(packed.read("files/.aliases"), alias)
        self.assertNotIn(str(self.source).encode(), manifest)
        self.assertNotIn(str(self.destination).encode(), manifest)
        self.assertEqual(json.loads(manifest)["configurations"]["alias"]["path"], ".aliases")
        self.assertEqual(set(flow.read_bundle(self.zip)["configurations"]), {"alias", "bash"})

        before, _ = self.cli(self.destination, "import", self.zip)
        self.assertIn("alias: replace", before)
        self.assertIn("bash: create", before)
        self.assertEqual((self.destination / ".aliases").read_bytes(), b"# original\n")
        self.assertEqual(self.b.backups(), [])
        self.cli(self.destination, "import", self.zip, "--apply", "--select", "alias")
        self.assertEqual((self.destination / ".aliases").read_bytes(), alias)
        self.assertFalse((self.destination / ".bashrc").exists())
        self.assertFalse((self.destination / ".vimrc").exists())
        self.assertEqual((self.destination / ".screenrc").read_bytes(), b"# unrelated\n")
        (backup,) = self.b.backups()
        repeated, _ = self.cli(self.destination, "import", self.zip, "--apply", "--select", "alias")
        self.assertIn("alias: unchanged", repeated)
        self.assertEqual(self.b.backups(), [backup])
        self.cli(self.destination, "restore", "alias", backup["id"])
        self.assertEqual((self.destination / ".aliases").read_bytes(), b"# original\n")
        self.cli(self.destination, "import", self.zip, "--apply", "--select", "vim", code=1)

    def test_bundle_ids_determine_target_even_if_entry_contains_a_path(self):
        flow.save(self.a, "vscode", "{}\r\n", None)
        bundle = flow.export_bundle(self.a, ["vscode"])
        decoy = self.outside / "decoy"
        bundle["configurations"]["vscode"]["destination"] = str(decoy)
        plan = flow.preview(self.b, bundle)
        target = self.destination / flow.target(self.b, "vscode").path
        self.assertEqual(plan[0]["path"], str(target))
        self.assertEqual(flow.apply(self.b, bundle, plan)[0]["action"], "create")
        self.assertEqual(target.read_bytes(), b"{}\r\n")
        self.assertFalse(decoy.exists())

    def test_export_internal_and_approved_external_links(self):
        internal = self.source / "shared"
        external = self.outside / "external"
        internal.write_bytes(b"# internal\r\n")
        external.write_bytes(b"# external\r\n")
        (self.source / ".aliases").symlink_to(internal.name)
        link = self.source / ".bashrc"
        link.symlink_to(external)
        self.cli(self.source, "export", self.zip, "alias", "bash", code=1)
        approvals = {"bash": str(external)}
        items = flow.review_export(self.a, ["alias", "bash"], approvals=approvals)
        self.cli(self.source, "export", self.zip, "alias", "bash",
                 "--approve-destination", f"bash={external}")
        with ZipFile(self.zip) as packed:
            self.assertNotIn(str(external).encode(), packed.read("manifest.json"))
        plan = flow.preview(self.b, flow.read_bundle(self.zip))
        self.assertEqual([row["action"] for row in plan], ["create", "create"])
        flow.apply(self.b, flow.read_bundle(self.zip), plan)
        for name in (".aliases", ".bashrc"):
            self.assertTrue((self.destination / name).is_file())
            self.assertFalse((self.destination / name).is_symlink())

        link.unlink()
        link.symlink_to(internal)
        with self.assertRaisesRegex(ConfigError, "destination changed"):
            flow.export_bundle(self.a, ["alias", "bash"], approvals=approvals,
                               reviewed=flow.export_revisions(items))
        link.unlink()
        link.symlink_to(external)
        with self.assertRaisesRegex(ConfigError, "review again"):
            flow.export_bundle(self.a, ["alias", "bash"], approvals=approvals,
                               reviewed=flow.export_revisions(items))

    def test_approved_import_retargeting_and_linked_restore(self):
        flow.save(self.a, "alias", "# incoming", None)
        bundle = flow.export_bundle(self.a, ["alias"])
        external = self.outside / "external"
        second = self.outside / "second"
        for path in (external, second):
            path.write_bytes(b"# original")
        link = self.destination / ".aliases"
        link.symlink_to(external)
        blocked, = flow.preview(self.b, bundle)
        self.assertEqual((blocked["action"], blocked["destination"]), ("blocked", str(external)))
        approvals = {"alias": str(external)}
        plan = flow.preview(self.b, bundle, approvals=approvals)
        self.assertEqual(plan[0]["approved_destination"], str(external))
        link.unlink()
        link.symlink_to(second)
        with self.assertRaisesRegex(ConfigError, "plan changed"):
            flow.apply(self.b, bundle, plan, approvals=approvals)
        self.assertEqual(second.read_bytes(), b"# original")
        self.assertEqual(self.b.backups(), [])
        link.unlink()
        link.symlink_to(external)
        result, = flow.apply(self.b, bundle, flow.preview(self.b, bundle, approvals=approvals),
                             approvals=approvals)
        self.assertTrue(link.is_symlink())
        self.assertEqual(external.read_bytes(), b"# incoming")
        self.b.restore(".aliases", result["backup"], approved=str(external))
        self.assertTrue(link.is_symlink())
        self.assertEqual(external.read_bytes(), b"# original")

    def test_sensitive_link_destinations_blocked_even_when_approved(self):
        credentials = self.outside / "auth.json"
        credentials.write_text("{}")
        (self.source / ".aliases").symlink_to(credentials)
        with self.assertRaisesRegex(ConfigError, "stores cannot be transferred"):
            flow.export_bundle(self.a, ["alias"], approvals={"alias": str(credentials)})
        flow.save(self.a, "git", "[core]\n", None)
        bundle = flow.export_bundle(self.a, ["git"])
        (self.destination / ".gitconfig").symlink_to(credentials)
        blocked, = flow.preview(self.b, bundle, approvals={"git": str(credentials)})
        self.assertEqual(blocked["action"], "blocked")

    def test_privacy_warning_and_credential_detection(self):
        flow.save(self.a, "alias", "cd /home/fixture/work\r\n", None)
        reviewed, = flow.review_export(self.a, ["alias"])
        self.assertIn("machine-specific", reviewed["warning"])
        for content in ("[remote]\nurl=https://fixture:fake@example.invalid\n",
                        "-----BEGIN OPENSSH PRIVATE KEY-----\n",
                        "# example ghp_" + "z" * 30):
            with self.subTest(content=content), self.assertRaisesRegex(ConfigError, "Possible credential"):
                flow.portable_text(content)

    def test_can_apply_unblocked_subset_and_report_partial_failure(self):
        for key in ("alias", "bash", "vim"):
            flow.save(self.a, key, "# incoming", None)
        bundle = flow.export_bundle(self.a, ["alias", "bash", "vim"])
        (self.destination / ".vimrc").symlink_to("missing")
        plan = flow.preview(self.b, bundle)
        save = flow.save
        def fail_bash(store, key, *args, **kwargs):
            if key == "bash":
                raise OSError("fixture failure")
            return save(store, key, *args, **kwargs)
        with patch.object(flow, "save", side_effect=fail_bash):
            alias, bash = flow.apply(self.b, bundle, plan, selected=["alias", "bash"])
        self.assertEqual((alias["action"], bash["action"]), ("create", "failed"))
        self.assertIn("fixture failure", bash["error"])
        self.b.restore(".aliases", alias["backup"])
        self.assertFalse((self.destination / ".aliases").exists())
        self.assertTrue((self.destination / ".vimrc").is_symlink())

    def test_nested_files_can_be_extracted_without_dotport_or_registered_for_import(self):
        # Same basename in different directories must remain distinct ZIP members.
        left, right = ".config/tool-a/settings.ini", ".config/tool-b/settings.ini"
        contents = b"\xef\xbb\xbf# caf\xc3\xa9  \r\n[example]\r\nkey = value\r"
        for key, path in (("tool-a", left), ("tool-b", right)):
            self.a.registry.add(key, path, name=f"Preferences for {key}", category="Tools", syntax="ini")
            flow.save(self.a, key, contents.decode() if key == "tool-a" else "different\n", None)
        flow.save(self.a, "git", "# Synthetic git\n", None)
        self.zip.write_bytes(flow.export_zip(self.a, ["tool-a", "tool-b", "git"]))

        extracted = self.root / "manual"
        with ZipFile(self.zip) as packed:
            packed.extractall(extracted)
        self.assertEqual((extracted / "files" / left).read_bytes(), contents)
        self.assertEqual((extracted / "files" / right).read_bytes(), b"different\n")
        bundle = flow.read_bundle(self.zip)
        plan = flow.preview(self.b, bundle)
        self.assertEqual([item["action"] for item in plan],
                         ["registration-required", "registration-required", "create"])
        self.assertEqual(plan[0]["registration"], {
            "path": left, "name": "Preferences for tool-a", "category": "Tools", "syntax": "ini",
        })
        with self.assertRaisesRegex(ConfigError, "registration-pending"):
            flow.apply(self.b, bundle, plan, selected=["tool-a", "git"])
        self.assertFalse((self.destination / ".gitconfig").exists())
        flow.apply(self.b, bundle, plan)
        self.assertTrue((self.destination / ".gitconfig").is_file())
        alt = "local/tool-a/alternate.ini"
        flow.register_import(self.b, bundle, "tool-a", proposal={**plan[0]["registration"], "path": alt})
        self.assertFalse((self.destination / "local").exists())
        self.assertEqual(ConfigStore(self.destination).registry.active()["tool-a"].path, alt)
        new_plan = flow.preview(self.b, bundle)
        flow.apply(self.b, bundle, new_plan, selected=["tool-a"])
        self.assertEqual((self.destination / alt).read_bytes(), contents)
        self.assertFalse((self.destination / left).exists())
        self.assertFalse((self.destination / right).exists())

    def test_registration_conflict_and_disabled_local_metadata(self):
        self.a.registry.add("tool", "source.ini", name="Source")
        flow.save(self.a, "tool", "# Synthetic\n", None)
        bundle = flow.decode_bundle(archive.unpack(flow.export_zip(self.a, ["tool"])))
        self.b.registry.add("other", "source.ini")
        proposal = flow.preview(self.b, bundle)[0]["registration"]
        with self.assertRaisesRegex(ConfigError, "already registered"):
            flow.register_import(self.b, bundle, "tool", proposal=proposal)
        with self.assertRaises(ConfigError):
            flow.register_import(self.b, bundle, "tool", proposal={**proposal, "path": "../escape"})
        self.b.registry.add("tool", "local.ini", name="Local", category="Local category")
        self.b.registry.set_enabled("tool", False)
        disabled, = flow.preview(self.b, bundle)
        self.assertEqual(disabled["status"], "disabled")
        self.assertEqual(disabled["registration"]["name"], "Local")
        with self.assertRaisesRegex(ConfigError, "re-enable"):
            flow.register_import(self.b, bundle, "tool", proposal=proposal)
        flow.register_import(self.b, bundle, "tool", enable_path="local.ini")
        self.assertFalse((self.destination / "local.ini").exists())
        with self.assertRaisesRegex(ConfigError, "does not require registration"):
            flow.register_import(self.b, bundle, "tool", proposal=proposal)
        flow.apply(self.b, bundle, flow.preview(self.b, bundle))
        self.assertEqual((self.destination / "local.ini").read_bytes(), b"# Synthetic\n")
        self.assertEqual(self.b.registry.active()["tool"].category, "Local category")

    def test_legacy_zip_custom_destination_must_be_supplied(self):
        self.a.registry.add("custom", "old.ini")
        flow.save(self.a, "custom", "# Synthetic v1\r\n", None)
        legacy = flow.export_bundle(self.a, ["custom"])
        legacy["configurations"]["custom"]["path"] = "do-not-use.ini"
        self.zip.write_bytes(archive.pack(flow.bundle_bytes(legacy)))
        bundle = flow.read_bundle(self.zip)
        row, = flow.preview(self.b, bundle)
        self.assertEqual(row["registration"]["path"], "")
        flow.register_import(self.b, bundle, "custom",
                             proposal={**row["registration"], "path": "new/config.ini"})
        flow.apply(self.b, bundle, flow.preview(self.b, bundle))
        self.assertEqual((self.destination / "new/config.ini").read_bytes(), b"# Synthetic v1\r\n")

    def test_backup_creation_verification_and_replacement_failure_preserve_original(self):
        original = b"# Existing\r\n"
        path = self.destination / ".gitconfig"
        path.write_bytes(original)
        previous = self.b.backup(".gitconfig")
        flow.save(self.a, "git", "# Synthetic incoming\n", None)
        bundle = flow.decode_bundle(archive.unpack(flow.export_zip(self.a, ["git"])))
        plan = flow.preview(self.b, bundle)
        for method, failure in (("_record", OSError("backup unavailable")),
                                ("_load_backup", ConfigError("Damaged backup"))):
            with self.subTest(method=method), patch.object(self.b, method, side_effect=failure):
                result, = flow.apply(self.b, bundle, plan)
                self.assertEqual(result["action"], "failed")
                self.assertEqual(path.read_bytes(), original)
        with patch("dotport.config.os.replace", side_effect=OSError("replacement unavailable")):
            result, = flow.apply(self.b, bundle, plan)
        self.assertEqual(result["action"], "failed")
        self.assertEqual(path.read_bytes(), original)
        self.assertIn(previous, {backup["id"] for backup in self.b.backups()})
        self.assertIn(result["backup"], {backup["id"] for backup in self.b.backups()})

    def test_zip_import_snapshot_records_reason_and_exact_displaced_bytes(self):
        original = b"# existing  \r\n"
        (self.destination / ".gitconfig").write_bytes(original)
        flow.save(self.a, "git", "# synthetic portable value\n", None)
        self.zip.write_bytes(flow.export_zip(self.a, ["git"]))
        self.cli(self.destination, "import", self.zip, "--apply")
        row, = self.b.backups()
        self.assertEqual(row["reason"], "import")
        self.assertEqual(self.b.preview_backup(".gitconfig", row["id"])[1], original)
        self.b.restore(".gitconfig", row["id"])
        self.assertEqual((self.destination / ".gitconfig").read_bytes(), original)


class ArchiveTests(unittest.TestCase):
    @staticmethod
    def make(names=("dotport.json",), data=b"{}", method=ZIP_DEFLATED):
        output = BytesIO()
        with ZipFile(output, "w", compression=method) as packed:
            for name in names:
                packed.writestr(name, data)
        return output.getvalue()

    def test_reject_malformed_compression_and_nonregular_entries(self):
        with self.assertRaisesRegex(ConfigError, "Expected"):
            archive.unpack(b"not a ZIP")
        with self.assertRaisesRegex(ConfigError, "Malformed"):
            archive.unpack(self.make()[:-20])
        with self.assertRaisesRegex(ConfigError, "compression"):
            archive.unpack(self.make(method=ZIP_BZIP2))
        link = ZipInfo("dotport.json")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        with self.assertRaisesRegex(ConfigError, "regular file"):
            archive.unpack(self.make((link,)))

    def test_reject_encrypted_and_corrupt_payloads(self):
        valid = self.make()
        encrypted = bytearray(valid)
        central = encrypted.index(b"PK\x01\x02")
        for offset in (6, central + 8):
            struct.pack_into("<H", encrypted, offset, 1)
        with self.assertRaisesRegex(ConfigError, "Encrypted"):
            archive.unpack(encrypted)
        broken = bytearray(valid)
        broken[30 + len("dotport.json")] ^= 0xff
        with self.assertRaisesRegex(ConfigError, "Malformed"):
            archive.unpack(broken)

    def test_reject_unexpected_and_duplicate_entries(self):
        cases = (("../dotport.json",), ("/dotport.json",), ("folder/dotport.json",),
                 ("dotport.json", "other"), ("dotport.json", "dotport.json"), ())
        for names in cases:
            with self.subTest(names=names), patch("warnings.warn"):
                with self.assertRaises(ConfigError):
                    archive.unpack(self.make(names))

    def test_reject_size_limits_and_invalid_manifest(self):
        with self.assertRaisesRegex(ConfigError, "compressed size"):
            archive.unpack(b"0" * (archive.MAX_ARCHIVE + 1))
        with self.assertRaisesRegex(ConfigError, "exceed"):
            archive.unpack(self.make(data=b"0" * (archive.MAX_BUNDLE + 1)))
        with self.assertRaisesRegex(ConfigError, "Duplicate"):
            flow.parse_bundle(b'{"version":2,"version":1}')
        with TemporaryDirectory() as folder:
            store = ConfigStore(folder)
            manifest = {"format": "dotport", "version": 2,
                        "configurations": {"alias": {"text": "fixture", "sha256": "bad"}}}
            with self.assertRaisesRegex(ConfigError, "version 1"):
                flow.decode_bundle(flow.bundle_bytes(manifest))
            manifest["version"] = 1
            bad = flow.parse_bundle(archive.unpack(archive.pack(flow.bundle_bytes(manifest))))
            with self.assertRaisesRegex(ConfigError, "checksum"):
                flow.preview(store, bad)

    def test_v2_rejects_mismatched_members_and_metadata(self):
        content = b"# Synthetic\n"
        entry = {"path": ".aliases", "name": "Aliases", "category": "Fixture", "syntax": "shell",
                 "size": len(content), "sha256": flow.revision(content)}
        cases = (
            ({"sha256": "bad"}, {"files/.aliases": content}, "checksum"),
            ({"size": True}, {"files/.aliases": content}, "wrong size"),
            ({"path": "/.aliases"}, {"files/.aliases": content}, "relative"),
            ({"unexpected": "field"}, {"files/.aliases": content}, "Invalid archive manifest"),
            ({"syntax": None}, {"files/.aliases": content}, "Invalid archive registration"),
            ({}, {"files/wrong": content}, "missing"),
            ({}, {"files/.aliases": content, "files/extra": content}, "not listed"),
        )
        for overrides, members, error in cases:
            with self.subTest(overrides=overrides, members=members):
                manifest = {"format": "dotport", "version": 2, "configurations": {"alias": entry | overrides}}
                output = BytesIO()
                with ZipFile(output, "w") as packed:
                    packed.writestr("manifest.json", json.dumps(manifest))
                    for name, payload in members.items():
                        packed.writestr(name, payload)
                with self.assertRaisesRegex(ConfigError, error):
                    flow.decode_bundle(archive.unpack(output.getvalue()))

    def test_v2_rejects_unsafe_member_paths_collisions_and_links(self):
        link = ZipInfo("files/link.ini")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for names in (("files/../escape",), ("files//absolute",), ("files/a/./b",),
                      ("files/C:/escape",), ("files/a\\b",), ("files/.codex/auth.json",),
                      ("files/a", "files/a/b"), ("files/a", "files/A"),
                      ("files/café.ini", "files/cafe\u0301.ini"),
                      ("files/a", "files/a"), ("files/a/",), (link,)):
            with self.subTest(names=names), patch("warnings.warn"), self.assertRaises(ConfigError):
                archive.unpack(self.make(("manifest.json", *names)))
