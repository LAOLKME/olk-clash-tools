"""Tray extension tests use only synthetic profiles in a private temporary folder."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from meter import extension
from meter.i18n import localize
from meter.service import Monitor
from tests.test_guard import Fake


INDEX = """# Profiles Config for Clash Verge

current: R1
items:
- uid: Script
  type: script
  file: Script.js
- uid: s1
  type: script
  file: s1.js
- uid: s2
  type: script
  file: s2.js
- uid: R1
  type: remote
  name: First
  url: https://example.invalid/private
  selected:
  - name: Sample
    now: Demo
  option:
    allow_auto_update: true
    script: s1
    login_password: fixture
- uid: R2
  type: local
  file: R2.yaml
  option:
    script: s2
"""
ORIGINAL = b"\xef\xbb\xbf// Custom code\r\nfunction main(config) { return config; }\r\n"


class ExtensionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.dict(os.environ, APPDATA=str(self.root)))
        self.folder = self.root / extension.CLIENTS[0]
        self.profiles = self.folder / "profiles"
        self.profiles.mkdir(parents=True)
        self.index = self.folder / "profiles.yaml"
        self.index.write_text(INDEX, encoding="utf-8-sig")
        self.script = self.profiles / "s1.js"
        self.backup = self.profiles / "s1.js.olk-backup"
        self.script.write_bytes(ORIGINAL)
        (self.profiles / "Script.js").write_bytes(b"// Global")
        (self.profiles / "s2.js").write_bytes(b"")
        self.reader = Fake()
        self.monitor = Monitor(":memory:", self.fail, self.reader)
        self.addCleanup(self.monitor.close)

    def files(self):
        return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def run_action(self, restore=False, confirm=lambda prompt: True):
        return self.monitor.change_extension(restore, confirm)

    def test_round_trip_preserves_every_byte_for_both_clients(self):
        for client in extension.CLIENTS:
            with self.subTest(client=client):
                if self.folder.name != client:
                    self.folder = self.folder.rename(self.root / client)
                script = self.folder / "profiles" / "s1.js"
                backup = script.with_suffix(".js.olk-backup")
                before = self.files()
                confirm = Mock(return_value=True)
                self.assertEqual(self.run_action(confirm=confirm).key, "extension.saved")
                prompt = confirm.call_args.args[0]
                for lang in ("en", "zh-CN"):
                    text = localize(prompt, lang)
                    self.assertIn("First", text)
                    self.assertIn(backup.name, text)
                    self.assertNotIn("private", text)
                    self.assertNotIn("fixture", text)
                self.assertEqual(backup.read_bytes(), ORIGINAL)
                installed = script.read_bytes()
                self.assertTrue(installed.startswith(extension.MARKER))
                self.assertEqual(installed.partition(b"\n")[2], extension.BUNDLE.read_bytes().replace(b"\r\n", b"\n"))
                self.assertEqual(self.files(), {**before, script: installed, backup: ORIGINAL})
                self.assertEqual(self.run_action(True).key, "extension.restored")
                self.assertEqual(self.files(), before)
        self.assertEqual((self.reader.checks, self.reader.writes), (0, []))

    def test_restore_survives_switch_and_empty_scripts(self):
        before = self.files()
        self.run_action()
        self.index.write_text(INDEX.replace("current: R1", "current: R2"), encoding="utf8")
        with self.assertRaises(extension.ExtensionError):
            self.run_action(True)
        self.run_action()
        self.assertEqual(self.backup.read_bytes(), ORIGINAL)
        self.run_action(True)
        self.index.write_bytes(before[self.index])
        with patch.object(extension, "BUNDLE", self.root / "missing"):
            self.run_action(True)
        self.assertEqual(self.files(), before)

    def test_cancel_and_already_installed_are_read_only(self):
        original = self.files()
        self.assertIsNone(self.run_action(confirm=lambda msg: False))
        self.assertEqual(self.files(), original)
        self.run_action()
        installed = self.files()
        with self.assertRaises(extension.ExtensionError) as exc:
            self.run_action()
        self.assertEqual(exc.exception.args[0].key, "extension.already")
        self.assertIsNone(self.run_action(True, lambda msg: False))
        self.assertEqual(self.files(), installed)

    def test_manual_install_has_no_invented_backup(self):
        self.script.write_bytes(extension.BUNDLE.read_bytes())
        before = self.files()
        for restore, key in [(True, "extension.noBackup"), (False, "extension.manual")]:
            with self.assertRaises(extension.ExtensionError) as exc:
                self.run_action(restore, self.fail)
            self.assertEqual(exc.exception.args[0].key, key)
        self.assertEqual(self.files(), before)

    def test_update_retains_first_backup(self):
        self.run_action()
        updated = self.root / "updated.js"
        updated.write_bytes(b"function main(config) {return config;}")
        with patch.object(extension, "BUNDLE", updated):
            confirm = Mock(return_value=True)
            self.run_action(confirm=confirm)
            self.assertEqual(confirm.call_args.args[0].key, "extension.confirmUpdate")
        self.assertTrue(self.script.read_bytes().endswith(updated.read_bytes()))
        self.assertEqual(self.backup.read_bytes(), ORIGINAL)
        self.run_action(True)
        self.assertEqual(self.script.read_bytes(), ORIGINAL)

    def test_recheck_after_dialog(self):
        def switch(prompt):
            self.index.write_text(INDEX.replace("current: R1", "current: R2"), encoding="utf8")
            return True

        def edit(prompt):
            self.script.write_bytes(b"// User edit")
            return True

        before = self.files()
        with self.assertRaises(extension.ExtensionError):
            self.run_action(confirm=switch)
        self.index.write_bytes(before[self.index])
        self.assertEqual(self.files(), before)
        with self.assertRaises(extension.ExtensionError):
            self.run_action(confirm=edit)
        self.assertEqual(self.files(), {**before, self.script: b"// User edit"})

    def test_refuse_missing_shared_and_unsafe_targets(self):
        variants = [
            INDEX.replace("current: R1", "current: R3"),
            INDEX.replace("current: R1", "current: R1\ncurrent: R2"),
            INDEX.replace("script: s1", "script: Script"),
            INDEX.replace("script: s1", "script: s2"),
            INDEX.replace("script: s1", "script: s1\n    script: s2"),
            INDEX.replace("script: s1", "script: ../s1"),
            INDEX.replace("script: s1", "rules: r1"),
            INDEX.replace("s1.js", "../s1.js"),
            INDEX.replace("s1.js", "Script.js"),
            INDEX.replace("s2.js", "S1.js"),
            INDEX.replace("- uid: s2", "- uid: s1"),
            INDEX.replace("type: remote", "type: merge"),
            INDEX.replace("s1", "CON"),
        ]
        for i, data in enumerate(variants):
            with self.subTest(i=i):
                self.index.write_text(data, encoding="utf8")
                before = self.files()
                with self.assertRaises(extension.ExtensionError):
                    self.run_action(confirm=self.fail)
                self.assertEqual(self.files(), before)

    def test_refuse_ambiguous_client_and_hardlinks(self):
        other = self.root / extension.CLIENTS[1]
        other.mkdir()
        index = other / "profiles.yaml"
        index.write_bytes(self.index.read_bytes())
        with self.assertRaises(extension.ExtensionError):
            self.run_action(confirm=self.fail)
        index.unlink()
        os.link(self.script, self.profiles / "linked.js")
        with self.assertRaises(extension.ExtensionError):
            self.run_action(confirm=self.fail)
        self.assertFalse(self.backup.exists())

    def test_edited_script_missing_or_invalid_backup_never_overwritten(self):
        self.run_action()
        installed = self.script.read_bytes()
        for script, backup in [(installed + b"// edited", ORIGINAL), (b"// changed", ORIGINAL),
                               (installed, b"invalid"), (installed, None)]:
            self.script.write_bytes(script)
            if backup is None:
                self.backup.unlink()
            else:
                self.backup.write_bytes(backup)
            before = self.files()
            for restore in (True, False):
                with self.assertRaises(extension.ExtensionError):
                    self.run_action(restore, self.fail)
                self.assertEqual(self.files(), before)

    def test_failed_replace_keeps_original_and_can_retry(self):
        for restore in (False, True):
            before = self.files()
            with patch.object(os, "replace", side_effect=PermissionError):
                with self.assertRaises(PermissionError):
                    self.run_action(restore)
            self.assertEqual(self.files(), before)
            self.run_action(restore)

    def test_full_disk_during_backup_leaves_no_partial_files(self):
        before = self.files()
        with patch.object(os, "fsync", side_effect=[None, OSError("Disk full")]):
            with self.assertRaises(OSError):
                self.run_action()
        self.assertEqual(self.files(), before)

    def test_concurrent_backup_is_never_overwritten(self):
        def create_backup(path, data):
            path.write_bytes(b"Existing backup")
            save(path, data)

        save = extension._save_original
        with patch.object(extension, "_save_original", create_backup):
            with self.assertRaises(FileExistsError):
                self.run_action()
        self.assertEqual(self.script.read_bytes(), ORIGINAL)
        self.assertEqual(self.backup.read_bytes(), b"Existing backup")

    def test_new_profile_with_default_script_and_indented_list(self):
        top, items = INDEX.split("items:\n")
        self.index.write_text(top + "items:\n" + "".join("  " + line for line in items.splitlines(True)))
        default = b"// Define main function (script entry)\n\nfunction main(config, profileName) {\n  return config;\n}\n"
        self.script.write_bytes(default)
        before = self.files()
        self.run_action()
        self.assertIn(b'choices.push("REJECT")', self.script.read_bytes())
        self.assertEqual(self.backup.read_bytes(), default)
        self.run_action(True)
        self.assertEqual(self.files(), before)

    def test_guard_change_during_dialog_prevents_restore(self):
        self.run_action()
        installed = self.files()

        def arm(prompt):
            self.monitor.db.configure(100, {}, mode="follow")
            return True

        with self.assertRaises(extension.ExtensionError) as exc:
            self.run_action(True, arm)
        self.assertEqual(exc.exception.args[0].key, "extension.guard")
        self.assertEqual(self.files(), installed)
        self.monitor.db.configure(100, {}, mode="alert")
        self.monitor.db.guard_update("2026-01-01", previous="Saved", target="REJECT")
        with self.assertRaises(extension.ExtensionError):
            self.run_action(True, self.fail)
        self.assertEqual(self.files(), installed)


@unittest.skipUnless(os.name == "nt", "Windows tray")
class TrayTests(unittest.TestCase):
    def test_native_menu_and_confirmation_in_both_languages(self):
        from meter import tray
        for lang in ("en", "zh-CN"):
            for command in (3, 4):
                instance = tray.Tray.__new__(tray.Tray)
                instance.locale = lang
                instance.window = 0
                instance.dialog_open = False
                instance.change_extension = Mock(side_effect=lambda restore, ask:
                                                 "done" if ask("test") else None)
                with patch.object(tray, "track", return_value=command), \
                     patch.object(tray, "activate"), patch.object(tray, "dialog", return_value=6) as box, \
                     patch.object(tray, "append") as add:
                    instance.window_proc(0, tray.MSG_TRAY, 0, 0x205)
                    captions = [call.args[-1] for call in add.call_args_list]
                    self.assertIn(tray.translate(lang, "tray.enable"), captions)
                    self.assertIn(tray.translate(lang, "tray.restore"), captions)
                    self.assertEqual(instance.change_extension.call_args.args[0], command == 4)
                    self.assertEqual(box.call_args_list[0].args[-1], 0x134)
                    self.assertEqual(box.call_count, 2)
                    self.assertFalse(instance.dialog_open)
