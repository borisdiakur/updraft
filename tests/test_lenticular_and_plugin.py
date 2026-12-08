import random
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
from updraft.constants import (
    LENTICULAR_CREATE_MIN_SOURCE_STRENGTH,
    LENTICULAR_CLOUD_NAMES,
)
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
                {"type": "Altostratus", "base_msl_m": 2000.0, "top_msl_m": 2400.0},
            ],
        )

        renderer.update(wave_map, weather, settings)

        self.assertEqual(len(self.fake_xp.loaded_paths), 2)
        self.assertTrue(all("updraft/" in p for p in self.fake_xp.loaded_paths))
        self.assertEqual(len(renderer.instances), 2)
        # Uses the highest non-CB layer midpoint (Stratus, 3000 m), not the lower one (2200 m)
        for pos in self.fake_xp.positions.values():
            self.assertAlmostEqual(pos[1], 3000.0)

        # Source fades below removal threshold -> instances destroyed
        source["render_strength"] = 0.0
        renderer.update(wave_map, weather, settings)
        self.assertEqual(len(renderer.instances), 0)
        self.assertEqual(len(self.fake_xp.destroyed), 2)


def _wave_source(source_id, latitude=47.0):
    return {
        "source_id": source_id,
        "state": "active",
        "render_strength": 1.0,
        "crest_elevation_msl_m": 1500.0,
        "latitude": latitude,
        "longitude": 11.0,
        "bearing_degrees": 180.0,
    }


def _wave_map(sources):
    return types.SimpleNamespace(
        regional_sources=sources,
        wind_to_bearing_degrees=90.0,
        lenticular_distances=lambda: (3750.0, 8750.0),
    )


class TestCloudShapeSelection(unittest.TestCase):
    def setUp(self):
        self.fake_xp = FakeLenticularXP()
        patcher = mock.patch("updraft.lenticular_clouds.xp", self.fake_xp)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.settings = Settings()
        self.settings.lenticular_clouds_enabled = True

    def loaded_stems(self):
        return {
            Path(path).stem.removeprefix("lenticular_")
            for path in self.fake_xp.loaded_paths
        }

    def test_pool_is_original_plus_all_variants(self):
        self.assertEqual(len(LENTICULAR_CLOUD_NAMES), 11)
        self.assertEqual(LENTICULAR_CLOUD_NAMES[0], "particle")

    def test_second_cloud_is_dim_copy_of_a_different_shape(self):
        for seed in range(50):
            renderer = LenticularCloudRenderer(rng=random.Random(seed))
            first, second = renderer._shapes_for(1)
            self.assertIn(first, LENTICULAR_CLOUD_NAMES)
            self.assertIn(second, LENTICULAR_CLOUD_NAMES)
            self.assertNotEqual(first, second)

    def test_creates_main_and_dim_asset_of_the_picked_shapes(self):
        renderer = LenticularCloudRenderer(rng=random.Random(3))
        first, second = renderer._shapes_for(1)

        renderer.update(_wave_map([_wave_source(1)]), None, self.settings)

        self.assertEqual(
            self.loaded_stems(),
            {first, f"{second}_second"},
        )

    def test_every_shape_gets_picked_eventually(self):
        seen_first = set()
        seen_second = set()
        for seed in range(300):
            first, second = LenticularCloudRenderer(
                rng=random.Random(seed)
            )._shapes_for(1)
            seen_first.add(first)
            seen_second.add(second)

        self.assertEqual(seen_first, set(LENTICULAR_CLOUD_NAMES))
        self.assertEqual(seen_second, set(LENTICULAR_CLOUD_NAMES))

    def test_shapes_stay_while_clouds_exist_and_repick_afterwards(self):
        renderer = LenticularCloudRenderer(rng=random.Random(5))
        source = _wave_source(1)
        wave_map = _wave_map([source])

        renderer.update(wave_map, None, self.settings)
        picked = renderer.source_shapes[1]
        renderer.update(wave_map, None, self.settings)
        self.assertEqual(renderer.source_shapes[1], picked)

        source["render_strength"] = 0.0
        renderer.update(wave_map, None, self.settings)
        self.assertEqual(renderer.instances, {})
        self.assertNotIn(1, renderer.source_shapes)

    def test_sources_pick_independently(self):
        renderer = LenticularCloudRenderer(rng=random.Random(11))
        sources = [_wave_source(i, 47.0 + i) for i in range(1, 6)]

        renderer.update(_wave_map(sources), None, self.settings)

        self.assertEqual(len(renderer.instances), 10)
        self.assertGreater(len(set(renderer.source_shapes.values())), 1)

    def test_assets_load_once_and_are_reused(self):
        renderer = LenticularCloudRenderer(rng=random.Random(2))
        sources = [_wave_source(i, 47.0 + i) for i in range(1, 8)]

        renderer.update(_wave_map(sources), None, self.settings)

        self.assertEqual(
            len(self.fake_xp.loaded_paths),
            len(set(self.fake_xp.loaded_paths)),
        )

    def test_missing_asset_falls_back_to_original_cloud(self):
        real_load = self.fake_xp.loadObject
        self.fake_xp.loadObject = lambda path: (
            None
            if "lenticular_particle" not in path
            else real_load(path)
        )
        renderer = LenticularCloudRenderer(rng=random.Random(4))

        renderer.update(_wave_map([_wave_source(1)]), None, self.settings)

        self.assertEqual(len(renderer.instances), 2)
        self.assertEqual(
            {Path(p).name for p in self.fake_xp.loaded_paths if "particle" in p},
            {"lenticular_particle.obj", "lenticular_particle_second.obj"},
        )

    def test_failed_asset_is_not_retried_every_update(self):
        self.fake_xp.loadObject = lambda path: (
            self.fake_xp.loaded_paths.append(path) or None
        )
        renderer = LenticularCloudRenderer(rng=random.Random(4))
        wave_map = _wave_map([_wave_source(1)])

        renderer.update(wave_map, None, self.settings)
        count = len(self.fake_xp.loaded_paths)
        renderer.update(wave_map, None, self.settings)

        self.assertEqual(renderer.instances, {})
        self.assertEqual(len(self.fake_xp.loaded_paths), count)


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
