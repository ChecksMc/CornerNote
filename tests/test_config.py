"""Core configuration works independently of the GTK frontend."""

import json
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import PropertyMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import config
import palette
import paths
import style


class CoreImportTests(unittest.TestCase):
    def test_notes_and_cli_import_without_frontend_modules(self):
        # A separate process proves imports do not succeed merely because
        # another test has already cached a frontend module in sys.modules.
        source = f"""
import importlib.abc
import runpy
import sys
sys.path.insert(0, {str(ROOT / 'src')!r})
class BlockFrontend(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {{'gi', 'style', 'desktop', 'main'}}:
            raise ImportError('Frontend import forbidden: ' + fullname)
sys.meta_path.insert(0, BlockFrontend())
import config
import palette
import obsidian
runpy.run_path({str(ROOT / 'corner-note')!r}, run_name='cornernote_cli_import_test')
assert 'style' not in sys.modules
assert 'gi' not in sys.modules
"""
        result = subprocess.run([sys.executable, "-c", source],
                                text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_style_keeps_existing_public_imports(self):
        for name in ("Config", "CONFIG_DIR", "CONFIG_PATH", "DEFAULTS", "LAYER_MODES",
                     "load_config", "save_config"):
            with self.subTest(name=name):
                self.assertIs(getattr(style, name), getattr(config, name))
        for name in ("Palette", "PALETTES", "PALETTE_KEYS", "PALETTE_LABELS",
                     "complete_palette", "builtin_palette", "get_palette", "palette_options"):
            with self.subTest(name=name):
                self.assertIs(getattr(style, name), getattr(palette, name))

    def test_css_palette_override_still_works_through_style(self):
        selected = dict(palette.builtin_palette("nord"), background="#123456")
        with patch.object(style, "get_palette", return_value=selected) as lookup:
            self.assertIn("#123456", style.build_css(config.DEFAULTS))
            lookup.assert_called_once_with(config.DEFAULTS)


class ConfigPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "config.json"

    def test_legacy_migrations_preserve_palette_and_unknown_settings(self):
        old_palette = dict(palette.PALETTES["nord"])
        self.path.write_text(json.dumps({
            "anim_ms": 140,
            "idle_fraction": 0.10,
            "layer": "top",
            "custom_palette": old_palette,
            "future_backend": {"enabled": True},
        }), encoding="utf-8")
        loaded = config.load_config(self.path)
        self.assertEqual((loaded["anim_ms"], loaded["idle_fraction"], loaded["layer"]),
                         (320, 0.04, "bottom"))
        self.assertEqual(loaded["custom_palette"], palette.complete_palette(old_palette))
        config.save_config(dict(loaded, _temporary_state="ignore me"), self.path)
        reloaded = config.load_config(self.path)
        self.assertEqual(reloaded["future_backend"], {"enabled": True})
        self.assertNotIn("_temporary_state", reloaded)

    def test_failed_atomic_replace_keeps_existing_config_and_cleans_temporary_file(self):
        self.path.write_text('{"note_filename": "Keep me.md"}\n', encoding="utf-8")
        before = self.path.read_bytes()
        with patch.object(config.os, "replace", side_effect=OSError("disk unavailable")):
            with self.assertRaisesRegex(OSError, "disk unavailable"):
                config.save_config(dict(config.DEFAULTS, note_filename="New.md"), self.path)
        self.assertEqual(self.path.read_bytes(), before)
        entries = list(self.path.parent.iterdir())
        self.assertEqual(len(entries), 1)
        self.assertTrue(os.path.samefile(entries[0], self.path))

    def test_loaded_mutable_values_do_not_change_future_defaults(self):
        first = config.load_config(self.path)
        first["folders"].append("Changed")
        first["custom_palette"]["background"] = "#ffffff"
        second = config.load_config(self.path)
        self.assertEqual(second["folders"], [])
        self.assertEqual(second["custom_palette"], config.DEFAULTS["custom_palette"])

    def test_startup_preference_preserves_legacy_behavior_until_explicitly_set(self):
        self.assertIsNone(config.load_config(self.path)["autostart"])
        for value, expected in ((True, True), (False, False), (None, None), ("false", None), (0, None)):
            with self.subTest(value=value):
                self.path.write_text(json.dumps({"autostart": value}), encoding="utf-8")
                self.assertIs(config.load_config(self.path)["autostart"], expected)


class PathProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_linux_xdg_config_location_and_home_fallback_are_unchanged(self):
        provider = paths.LinuxPaths()
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.root)}):
            self.assertEqual(provider.config_path, self.root / "cornernote/config.json")
        with patch.dict(os.environ, {}, clear=True), patch.object(Path, "home", return_value=self.root):
            self.assertEqual(provider.config_path, self.root / ".config/cornernote/config.json")

    def test_linux_runtime_expansion_and_uid_fallback_are_unchanged(self):
        provider = paths.LinuxPaths()
        with patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.root)}):
            self.assertEqual(provider.expand("${XDG_RUNTIME_DIR}/cornernote.sock"),
                             str(self.root / "cornernote.sock"))
        with patch.dict(os.environ, {}, clear=True), patch.object(paths.os, "getuid", return_value=4242, create=True):
            self.assertEqual(provider.expand("${XDG_RUNTIME_DIR}/cornernote.sock"),
                             "/tmp/cornernote-4242/cornernote.sock")

    def test_linux_home_and_other_environment_variables_still_expand(self):
        provider = paths.LinuxPaths()
        self.assertEqual(provider.expand("~/Documents"), str(Path.home() / "Documents"))
        with patch.dict(os.environ, {"CORNERNOTE_PATH_TEST": str(self.root)}):
            self.assertEqual(provider.expand("${CORNERNOTE_PATH_TEST}/notes.md"),
                             str(self.root / "notes.md"))

    def test_default_loading_still_uses_config_path_compatibility_constant(self):
        default = self.root / "default.json"
        default.write_text('{"note_filename": "Default.md"}', encoding="utf-8")
        with patch.object(config, "CONFIG_PATH", default), patch.dict(os.environ, {"XDG_CONFIG_HOME": "/unused"}):
            self.assertEqual(config.load_config()["note_filename"], "Default.md")

    def test_injected_provider_works_without_linux_uid_or_xdg_environment(self):
        class SyntheticPaths:
            config_path = self.root / "portable-settings.json"

            def expand(self, value):
                return value.replace("@storage@", "portable-store")

        provider = SyntheticPaths()
        provider.config_path.write_text(json.dumps({
            "socket_path": "@storage@/endpoint",
            "default_vault_path": "@storage@/vault",
            "background_image": "@storage@/paper.png",
            "future_platform": {"setting": "keep"},
        }), encoding="utf-8")
        with patch.dict(os.environ, {}, clear=True), \
             patch.object(paths.os, "getuid", side_effect=AttributeError("unavailable"), create=True), \
             patch.object(paths.LinuxPaths, "config_path", new_callable=PropertyMock,
                          side_effect=AssertionError("Linux default requested")):
            loaded = config.load_config(paths=provider)
        self.assertEqual(loaded["socket_path"], "portable-store/endpoint")
        self.assertEqual(loaded["default_vault_path"], "portable-store/vault")
        self.assertEqual(loaded["background_image"], "portable-store/paper.png")
        self.assertEqual(loaded["future_platform"], {"setting": "keep"})

    def test_explicit_config_path_overrides_injected_provider_default(self):
        class SyntheticPaths:
            config_path = self.root / "provider-default.json"

            def expand(self, value):
                return value

        provider = SyntheticPaths()
        provider.config_path.write_text('{"note_filename": "Provider.md"}', encoding="utf-8")
        override = self.root / "override.json"
        override.write_text('{"note_filename": "Override.md", "future_option": 3}', encoding="utf-8")
        loaded = config.load_config(override, paths=provider)
        self.assertEqual(loaded["note_filename"], "Override.md")
        self.assertEqual(loaded["future_option"], 3)

    def test_default_provider_follows_host_platform(self):
        with patch.object(paths.sys, "platform", "win32"):
            self.assertIsInstance(paths.default_paths(), paths.WindowsPaths)
        with patch.object(paths.sys, "platform", "linux"):
            self.assertIsInstance(paths.default_paths(), paths.LinuxPaths)

    def test_windows_appdata_locations_do_not_use_xdg_or_unix_uid(self):
        roaming, local = self.root / "Roaming", self.root / "Local"
        provider = paths.WindowsPaths()
        with patch.dict(os.environ, {
            "APPDATA": str(roaming), "LOCALAPPDATA": str(local),
            "XDG_CONFIG_HOME": "/wrong/config", "XDG_RUNTIME_DIR": "/wrong/runtime",
        }, clear=True), patch.object(paths.os, "getuid", side_effect=AssertionError("Unix UID requested"), create=True):
            self.assertEqual(provider.config_path, roaming / "CornerNote/config.json")
            self.assertEqual(provider.runtime_dir, local / "CornerNote")
            self.assertEqual(provider.expand("${XDG_RUNTIME_DIR}/cornernote.sock"),
                             str(local / "CornerNote") + "/cornernote.sock")

    def test_windows_home_fallback_uses_windows_profile_instead_of_msys_home(self):
        profile = self.root / "Windows profile"
        provider = paths.WindowsPaths()
        with patch.dict(os.environ, {"USERPROFILE": str(profile), "HOME": "/msys/home/other"}, clear=True):
            self.assertEqual(provider.config_path, profile / "AppData/Roaming/CornerNote/config.json")
            self.assertEqual(provider.runtime_dir, profile / "AppData/Local/CornerNote")
            self.assertEqual(provider.expand("~/Documents"), str(profile) + "/Documents")

    def test_windows_variables_accept_percent_and_dollar_notation_case_insensitively(self):
        provider = paths.WindowsPaths()
        folder = str(self.root / "Notes and drafts")
        with patch.dict(os.environ, {"CORNERNOTE_STORE": folder}, clear=True):
            for value in ("%cornernote_store%/note.md", "${CORNERNOTE_STORE}/note.md", "$CORNERNOTE_STORE/note.md"):
                with self.subTest(value=value):
                    self.assertEqual(provider.expand(value), folder + "/note.md")
            self.assertEqual(provider.expand("%MISSING%/${MISSING}/$MISSING"),
                             "%MISSING%/${MISSING}/$MISSING")

    def test_windows_expansion_does_not_resolve_unrequested_profile_paths(self):
        provider = paths.WindowsPaths()
        with patch.dict(os.environ, {"CORNERNOTE_STORE": "notes"}, clear=True), \
                patch.object(paths.WindowsPaths, "runtime_dir", new_callable=PropertyMock,
                             side_effect=AssertionError("runtime directory not requested")), \
                patch.object(Path, "home", side_effect=RuntimeError("No Windows profile")):
            self.assertEqual(provider.expand("%cornernote_store%/note.md"), "notes/note.md")
            self.assertEqual(provider.expand("${MISSING}"), "${MISSING}")
            self.assertEqual(provider.expand("relative.md"), "relative.md")

    def test_windows_configuration_loads_existing_schema_and_metadata_location(self):
        roaming, local = self.root / "Roaming", self.root / "Local"
        profile = self.root / "Profile"
        provider = paths.WindowsPaths()
        with patch.dict(os.environ, {
            "APPDATA": str(roaming), "LOCALAPPDATA": str(local), "USERPROFILE": str(profile),
        }, clear=True), patch.object(paths.os, "getuid", side_effect=AssertionError("Unix UID requested"), create=True):
            loaded = config.load_config(paths=provider)
        self.assertEqual(Path(loaded["socket_path"]), local / "CornerNote/cornernote.sock")
        self.assertEqual(Path(loaded["default_vault_path"]), profile / "Documents")
        self.assertEqual(loaded["layer"], "bottom")
        self.assertEqual(loaded["theme_source"], "plasma")

    def test_config_module_uses_windows_provider_for_import_time_defaults(self):
        roaming = self.root / "Roaming"
        spec = importlib.util.spec_from_file_location("cornernote_test_windows_config", ROOT / "src/config.py")
        module = importlib.util.module_from_spec(spec)
        with patch.object(paths.sys, "platform", "win32"), \
             patch.dict(os.environ, {"APPDATA": str(roaming)}, clear=True):
            spec.loader.exec_module(module)
        self.assertEqual(module.CONFIG_PATH, roaming / "CornerNote/config.json")
        self.assertIsInstance(module._DEFAULT_PATHS, paths.WindowsPaths)


if __name__ == "__main__":
    unittest.main()
