"""Core configuration works independently of the GTK frontend."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import config
import palette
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
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_loaded_mutable_values_do_not_change_future_defaults(self):
        first = config.load_config(self.path)
        first["folders"].append("Changed")
        first["custom_palette"]["background"] = "#ffffff"
        second = config.load_config(self.path)
        self.assertEqual(second["folders"], [])
        self.assertEqual(second["custom_palette"], config.DEFAULTS["custom_palette"])


if __name__ == "__main__":
    unittest.main()
