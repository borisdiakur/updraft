import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

if "XPPython3" not in sys.modules:
    _xp_pkg = types.ModuleType("XPPython3")
    _xp_pkg.xp = mock.MagicMock()
    _xp_pkg.xp_imgui = mock.MagicMock()
    sys.modules["XPPython3"] = _xp_pkg

if "imgui" not in sys.modules:
    sys.modules["imgui"] = mock.MagicMock()

from src import PI_Updraft
from src.updraft import aircraft_state as src_aircraft_state
from src.updraft import force_backend as src_force_backend
from src.updraft import lenticular_clouds as src_lenticular_clouds
from src.updraft import terrain_state as src_terrain_state
from src.updraft import weather_state as src_weather_state
from updraft.constants import LENTICULAR_CREATE_MIN_SOURCE_STRENGTH
from updraft.lenticular_clouds import LenticularCloudRenderer
from updraft.settings import Settings


class FakeLenticularXP:
    def __init__(self):
        self.loaded_paths = []
        self.created = []
        self.destroyed = []
        self.positions = {}
        self._next_id = 1

    def loadObject(self, path):
        self.loaded_paths.append(path)
        return f"obj:{path}"

    def createInstance(self, obj_ref):
        inst = f"inst:{self._next_id}:{obj_ref}"
        self._next_id += 1
        self.created.append(inst)
        return inst

    def destroyInstance(self, inst):
        self.destroyed.append(inst)

    def worldToLocal(self, lat, lon, alt):
        return (lon * 100.0, alt, lat * 100.0)

    def instanceSetPosition(self, inst, pos):
        self.positions[inst] = pos


class TestLenticularCloudRenderer(unittest.TestCase):
    def setUp(self):
        self.fake_xp = FakeLenticularXP()
        self.patcher = mock.patch("updraft.lenticular_clouds.xp", self.fake_xp)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def test_creates_positions_and_cleans_up_instances(self):
        renderer = LenticularCloudRenderer()
        settings = Settings()
        settings.lenticular_clouds_enabled = True

        source = {
            "source_id": 1,
            "state": "active",
            "render_strength": max(0.5, LENTICULAR_CREATE_MIN_SOURCE_STRENGTH),
            "crest_elevation_msl_m": 1500.0,
            "latitude": 47.0,
            "longitude": 11.0,
            "bearing_degrees": 180.0,
        }
        wave_map = types.SimpleNamespace(
            regional_sources=[source],
            wind_to_bearing_degrees=90.0,
            lenticular_distances=lambda: (3750.0, 8750.0),
        )
        weather = types.SimpleNamespace(
            available=True,
            cloud_layers=[
                {"type": "Cumulonimbus", "base_msl_m": 2500.0, "top_msl_m": 3000.0},
                {"type": "Stratus", "base_msl_m": 2800.0, "top_msl_m": 3200.0},
            ],
        )

        renderer.update(wave_map, weather, settings)

        self.assertEqual(len(self.fake_xp.loaded_paths), 2)
        self.assertTrue(all("updraft/" in p for p in self.fake_xp.loaded_paths))
        self.assertEqual(len(renderer.instances), 2)
        # Uses non-CB Stratus layer midpoint (3000 m) instead of default 1500 + 2500 = 4000 m
        for pos in self.fake_xp.positions.values():
            self.assertAlmostEqual(pos[1], 3000.0)

        # Source fades below removal threshold -> instances destroyed
        source["render_strength"] = 0.0
        renderer.update(wave_map, weather, settings)
        self.assertEqual(len(renderer.instances), 0)
        self.assertEqual(len(self.fake_xp.destroyed), 2)


class TestPythonInterface(unittest.TestCase):
    def test_lifecycle_and_subsystem_isolation(self):
        fake_xp = mock.MagicMock()
        fake_xp.findDataRef.return_value = 1
        fake_xp.getDataf.return_value = 0.0
        fake_xp.getDatad.return_value = 0.0
        fake_xp.getDatai.return_value = 0
        fake_xp.createProbe.return_value = "probe"
        fake_xp.getWeatherAtLocation.return_value = None
        fake_xp_imgui = mock.MagicMock()

        with (
            mock.patch.object(PI_Updraft, "xp", fake_xp),
            mock.patch.object(PI_Updraft, "xp_imgui", fake_xp_imgui),
            mock.patch.object(src_aircraft_state, "xp", fake_xp),
            mock.patch.object(src_weather_state, "xp", fake_xp),
            mock.patch.object(src_terrain_state, "xp", fake_xp),
            mock.patch.object(src_force_backend, "xp", fake_xp),
            mock.patch.object(src_lenticular_clouds, "xp", fake_xp),
            tempfile.TemporaryDirectory() as tmp,
        ):
            pi = PI_Updraft.PythonInterface()
            pi.settings_file_path = Path(tmp) / "Updraft_settings.json"
            try:
                name, sig, _desc = pi.XPluginStart()
                self.assertEqual(name, "Updraft")
                self.assertEqual(sig, "de.borisdiakur.updraft")

                self.assertEqual(pi.XPluginEnable(), 1)

                # Verify flight_loop_callback executes all steps without error
                with mock.patch.object(pi.cloud_radar, "update"):
                    interval = pi.flight_loop_callback(0.25, 0.25, 1, None)
                    self.assertEqual(interval, 0.25)
                    self.assertEqual(pi.subsystem_errors, {})

                # Failing subsystem is isolated and recorded without raising
                def boom():
                    raise RuntimeError("boom")

                pi.run_step("broken", boom)
                self.assertIn("broken", pi.subsystem_errors)
                self.assertIn("SUBSYSTEM FAILING", pi.get_effect_status())

                pi.XPluginDisable()
            finally:
                pi.XPluginStop()
            self.assertTrue(pi.settings_file_path.exists())


if __name__ == "__main__":
    unittest.main()
