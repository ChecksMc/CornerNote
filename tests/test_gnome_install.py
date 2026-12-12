"""The optional Shell installer changes only its verified per-user extension."""

import importlib.util
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "gnome_installer", ROOT / "packaging/gnome/install_extension.py"
)
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


@unittest.skipUnless(shutil.which("glib-compile-schemas"), "GLib schema compiler required")
class GnomeInstallerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.root = self.base / "source checkout with spaces"
        self.source = self.root / "extensions" / installer.UUID
        self.source.mkdir(parents=True)
        for name in ("extension.js", "stylesheet.css", "prefs.js"):
            (self.source / name).write_text(f"original {name}", encoding="utf-8")
        (self.source / "schemas").mkdir()
        schema = Path("schemas") / installer.SCHEMA
        shutil.copyfile(ROOT / "extensions" / installer.UUID / schema, self.source / schema)
        (self.source / "metadata.json").write_text(
            json.dumps({"uuid": installer.UUID, "shell-version": ["45"]}), encoding="utf-8"
        )
        (self.root / "corner-note").write_text("# launcher", encoding="utf-8")
        self.data = self.base / "user data with spaces"
        self.environment = patch.dict(os.environ, {"XDG_DATA_HOME": str(self.data), "CORNERNOTE_CONFIG": ""})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def install(self, **kwargs):
        return installer.install(self.root, **kwargs)

    def test_installs_payload_and_argv_with_spaces(self):
        config = self.base / "notes config" / "config.json"
        with patch.dict(os.environ, {"CORNERNOTE_CONFIG": str(config)}):
            destination = self.install()
        self.assertEqual(destination, self.data / "gnome-shell/extensions" / installer.UUID)
        self.assertEqual({path.name for path in destination.iterdir()}, installer.OWNED_FILES | {"schemas"})
        self.assertEqual({path.name for path in (destination / "schemas").iterdir()}, installer.OWNED_SCHEMA_FILES)
        bridge = json.loads((destination / "bridge.json").read_text(encoding="utf-8"))
        self.assertTrue(Path(bridge["command"][0]).is_absolute())
        self.assertEqual(bridge["command"][1], str(self.root / "corner-note"))
        self.assertEqual(bridge["config_path"], str(config))

    def test_default_config_is_resolved_by_bridge_not_pinned_during_installation(self):
        destination = self.install()
        bridge = json.loads((destination / "bridge.json").read_text(encoding="utf-8"))
        self.assertNotIn("config_path", bridge)

    def test_reinstall_replaces_owned_files_and_leaves_other_extensions(self):
        destination = self.install()
        unrelated = destination.parent / "unrelated@example.org"
        unrelated.mkdir()
        (unrelated / "keep.txt").write_text("untouched", encoding="utf-8")
        (self.source / "extension.js").write_text("updated extension", encoding="utf-8")
        self.install()
        self.assertEqual((destination / "extension.js").read_text(encoding="utf-8"), "updated extension")
        self.assertEqual((unrelated / "keep.txt").read_text(encoding="utf-8"), "untouched")
        self.assertFalse(any(path.name.startswith(f".{installer.UUID}") for path in destination.parent.iterdir()))

    def test_unknown_content_is_preserved_and_prevents_reinstall_or_uninstall(self):
        destination = self.install()
        (destination / "my-custom-file.txt").write_text("preserve me", encoding="utf-8")
        for action in (self.install, installer.uninstall):
            with self.assertRaisesRegex(ValueError, "unrecognized"):
                action()
        self.assertEqual((destination / "my-custom-file.txt").read_text(encoding="utf-8"), "preserve me")
        self.assertTrue((destination / "extension.js").exists())

    def test_wrong_uuid_is_preserved(self):
        destination = self.install()
        (destination / "metadata.json").write_text('{"uuid": "other@example.org"}', encoding="utf-8")
        for action in (self.install, installer.uninstall):
            with self.assertRaisesRegex(ValueError, "does not identify"):
                action()
        self.assertTrue(destination.exists())

    def test_uninstall_cli_refuses_unrelated_directory_and_reports_error(self):
        destination = installer.extension_directory()
        destination.mkdir(parents=True)
        marker = destination / "unrelated.txt"
        marker.write_text("preserved", encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(ROOT / "packaging/gnome/install_extension.py"), "--uninstall"],
            text=True, capture_output=True, check=False,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("unrecognized extension content", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(marker.read_text(encoding="utf-8"), "preserved")

    @unittest.skipIf(os.name == "nt", "symlinks require optional Windows developer mode")
    def test_symlink_destination_is_not_followed(self):
        destination = installer.extension_directory()
        destination.parent.mkdir(parents=True)
        unrelated = self.base / "unrelated"
        unrelated.mkdir()
        destination.symlink_to(unrelated, target_is_directory=True)
        for action in (self.install, installer.uninstall):
            with self.assertRaisesRegex(ValueError, "symbolic-link"):
                action()
        self.assertTrue(destination.is_symlink())
        self.assertTrue(unrelated.is_dir())

    def test_missing_payload_leaves_existing_extension_unchanged(self):
        destination = self.install()
        before = (destination / "extension.js").read_bytes()
        (self.source / "stylesheet.css").unlink()
        with self.assertRaisesRegex(ValueError, "Missing extension source"):
            self.install()
        self.assertEqual((destination / "extension.js").read_bytes(), before)

    def test_failed_publication_restores_old_installation(self):
        destination = self.install()
        original_rename = Path.rename

        def fail_stage(path, target):
            if ".stage-" in path.name:
                raise OSError("publication failed")
            return original_rename(path, target)

        with patch.object(Path, "rename", fail_stage):
            with self.assertRaisesRegex(OSError, "publication failed"):
                self.install()
        self.assertEqual((destination / "extension.js").read_text(encoding="utf-8"), "original extension.js")
        self.assertEqual(list(destination.parent.iterdir()), [destination])

    def test_uninstall_preserves_checkout_and_config_and_is_idempotent(self):
        destination = self.install()
        config = self.base / "config.json"
        config.write_text('{"preserved":true}', encoding="utf-8")
        installer.uninstall()
        installer.uninstall()
        self.assertFalse(destination.exists())
        self.assertTrue((self.root / "corner-note").exists())
        self.assertEqual(config.read_text(encoding="utf-8"), '{"preserved":true}')


if __name__ == "__main__":
    unittest.main()
