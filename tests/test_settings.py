import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from updraft.constants import SETTINGS_SCHEMA_VERSION
from updraft.settings import Settings
from updraft.settings_store import load_settings, save_settings


class TestSettings(unittest.TestCase):
    def test_validate_clamps_and_falls_back_on_invalid_values(self):
        settings = Settings()
        settings.thermal_strength_mps = 99.0
        settings.wave_strength_mps = -5.0
        settings.thermal_gate_mode = "invalid_mode"
        settings.cloud_thermal_frequency = "not_a_number"
        settings.master_enabled = 0

        settings.validate()

        self.assertFalse(settings.master_enabled)
        self.assertEqual(settings.thermal_strength_mps, 6.0)
        self.assertEqual(settings.wave_strength_mps, 0.0)

        settings.wave_strength_mps = 99.0
        settings.validate()
        self.assertEqual(settings.wave_strength_mps, Settings.WAVE_STRENGTH_MAX_MPS)
        self.assertEqual(Settings.WAVE_STRENGTH_MAX_MPS, 6.0)
        self.assertEqual(settings.thermal_gate_mode, "automatic")
        self.assertAlmostEqual(settings.cloud_thermal_frequency, 0.80)

    def test_dict_round_trip_and_schema_validation(self):
        settings = Settings()
        settings.thermal_strength_mps = 4.2
        settings.wave_force_enabled = False
        settings.lenticular_clouds_enabled = False

        data = settings.to_dict()
        self.assertEqual(data["schema_version"], SETTINGS_SCHEMA_VERSION)

        loaded = Settings()
        loaded.load_from_dict(data)
        self.assertAlmostEqual(loaded.thermal_strength_mps, 4.2)
        self.assertFalse(loaded.wave_force_enabled)
        self.assertFalse(loaded.lenticular_clouds_enabled)

        with self.assertRaises(ValueError):
            loaded.load_from_dict("not_a_dict")

        with self.assertRaises(ValueError):
            loaded.load_from_dict({"schema_version": SETTINGS_SCHEMA_VERSION + 1})

    def test_reset_to_defaults(self):
        settings = Settings()
        settings.master_enabled = False
        settings.thermal_strength_mps = 5.5
        settings.wave_force_enabled = False
        settings.wave_rotor_enabled = False
        settings.lenticular_clouds_enabled = False
        settings.reset_to_defaults()
        self.assertTrue(settings.master_enabled)
        self.assertEqual(settings.thermal_strength_mps, 2.0)
        self.assertTrue(settings.wave_force_enabled)
        self.assertTrue(settings.wave_rotor_enabled)
        self.assertTrue(settings.lenticular_clouds_enabled)


class TestSettingsStore(unittest.TestCase):
    def test_missing_file_uses_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "missing.json"
            settings = Settings()
            message = load_settings(settings, path)
            self.assertEqual(message, "Using default settings.")

    def test_save_and_load_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Updraft_settings.json"
            settings = Settings()
            settings.thermal_strength_mps = 3.5
            settings.wave_rotor_enabled = False

            save_msg = save_settings(settings, path)
            self.assertEqual(save_msg, "Settings saved.")
            self.assertTrue(path.exists())

            reloaded = Settings()
            load_msg = load_settings(reloaded, path)
            self.assertEqual(load_msg, "Settings loaded.")
            self.assertAlmostEqual(reloaded.thermal_strength_mps, 3.5)
            self.assertFalse(reloaded.wave_rotor_enabled)

    def test_corrupt_file_resets_to_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text(json.dumps({"schema_version": 999}), encoding="utf-8")

            settings = Settings()
            settings.thermal_strength_mps = 5.0
            message = load_settings(settings, path)

            self.assertEqual(message, "Settings could not be loaded; using defaults.")
            self.assertEqual(settings.thermal_strength_mps, 2.0)


if __name__ == "__main__":
    unittest.main()
