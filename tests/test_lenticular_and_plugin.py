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
    LENTICULAR_CLOUD_NAMES,
    LENTICULAR_FULL_ALTITUDE_MIN_SOURCE_STRENGTH,
    LENTICULAR_INSPECTION_ALTITUDE_STEP_M,
    LENTICULAR_INSPECTION_BASE_OFFSET_M,
    LENTICULAR_INSPECTION_SECONDARY_STACK_EAST_M,
)
from updraft.lenticular_clouds import (
    LenticularCloudRenderer,
    primary_cloud_filenames,
    secondary_cloud_filenames,
)
from updraft.settings import Settings
from updraft.ui import ControlPanel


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
            "render_strength": max(
                0.5, LENTICULAR_FULL_ALTITUDE_MIN_SOURCE_STRENGTH
            ),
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

    def test_clouds_beyond_blocking_terrain_are_not_shown(self):
        renderer = LenticularCloudRenderer()
        settings = Settings()
        settings.lenticular_clouds_enabled = True

        source = {
            "source_id": 1,
            "state": "active",
            "render_strength": 1.0,
            "crest_elevation_msl_m": 1500.0,
            "latitude": 47.0,
            "longitude": 11.0,
            "bearing_degrees": 180.0,
            # The train breaks 5 km downwind: first cloud (3.75 km)
            # stays, second (8.75 km) must not appear.
            "blocked_downwind_m": 5000.0,
        }
        wave_map = types.SimpleNamespace(
            regional_sources=[source],
            wind_to_bearing_degrees=90.0,
            lenticular_distances=lambda: (3750.0, 8750.0),
        )
        weather = types.SimpleNamespace(
            available=True, cloud_layers=[]
        )

        renderer.update(wave_map, weather, settings)
        self.assertEqual(len(renderer.instances), 1)

        # The blocker moves in front of the first cloud too: the
        # existing instance sinks out over its fade duration instead
        # of popping, and is destroyed only when the sink completes.
        source["blocked_downwind_m"] = 1000.0
        renderer.update(wave_map, weather, settings)
        self.assertEqual(len(renderer.instances), 0)
        self.assertEqual(len(self.fake_xp.destroyed), 0)
        self.assertEqual(len(renderer.fading_instances), 1)

        for _ in range(130):
            renderer.update(wave_map, weather, settings)

        self.assertEqual(len(renderer.fading_instances), 0)
        self.assertEqual(len(self.fake_xp.destroyed), 1)


    def test_clouds_follow_the_smoothed_geometry_wind(self):
        # Cloud placement uses the smoothed geometry wind the bands
        # glide along, not the raw sampled wind (which can jump).
        renderer = LenticularCloudRenderer()
        settings = Settings()
        settings.lenticular_clouds_enabled = True
        source = {
            "source_id": 1,
            "state": "active",
            "render_strength": 1.0,
            "crest_elevation_msl_m": 1500.0,
            "latitude": 47.0,
            "longitude": 11.0,
            "bearing_degrees": 180.0,
        }
        wave_map = types.SimpleNamespace(
            regional_sources=[source],
            wind_to_bearing_degrees=90.0,
            _geometry_wind_bearing=lambda: 0.0,
            lenticular_distances=lambda: (3750.0, 8750.0),
        )
        weather = types.SimpleNamespace(
            available=True,
            cloud_layers=[
                {"type": "Stratus", "base_msl_m": 2800.0, "top_msl_m": 3200.0}
            ],
        )

        renderer.update(wave_map, weather, settings)

        self.assertEqual(len(renderer.instances), 2)
        for pos in self.fake_xp.positions.values():
            # North (smoothed 0 deg), not east (raw 90 deg):
            # z is latitude*100 in the fake, x is longitude*100.
            self.assertGreater(pos[2], 4702.0)
            self.assertLess(pos[0], 1100.05)

    def test_all_clouds_share_one_level_and_unsuitable_crest_gets_none(self):
        renderer = LenticularCloudRenderer()
        settings = Settings()
        settings.lenticular_clouds_enabled = True

        def located(source_id, crest_msl_m):
            return {
                "source_id": source_id,
                "state": "active",
                "render_strength": 1.0,
                "crest_elevation_msl_m": crest_msl_m,
                "latitude": 47.0,
                "longitude": 11.0,
                "bearing_degrees": 180.0,
            }

        wave_map = types.SimpleNamespace(
            regional_sources=[
                located(1, 1500.0),
                located(2, 2000.0),
                # Crest too high for the shared level (3000 < 2600+800):
                # this source gets no cloud rather than a lower one.
                located(3, 2600.0),
            ],
            wind_to_bearing_degrees=90.0,
            lenticular_distances=lambda: (3750.0, 8750.0),
        )
        weather = types.SimpleNamespace(
            available=True,
            cloud_layers=[
                {"type": "Stratus", "base_msl_m": 2800.0, "top_msl_m": 3200.0}
            ],
        )

        renderer.update(wave_map, weather, settings)

        self.assertEqual(
            {key[0] for key in renderer.instances}, {1, 2}
        )
        self.assertEqual(
            {pos[1] for pos in self.fake_xp.positions.values()}, {3000.0}
        )

    def test_cloud_sinks_as_its_wave_fades(self):
        renderer = LenticularCloudRenderer()
        settings = Settings()
        settings.lenticular_clouds_enabled = True
        source = {
            "source_id": 1,
            "state": "active",
            "render_strength": 1.0,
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
                {"type": "Stratus", "base_msl_m": 2800.0, "top_msl_m": 3200.0}
            ],
        )

        renderer.update(wave_map, weather, settings)
        for pos in self.fake_xp.positions.values():
            self.assertAlmostEqual(pos[1], 3000.0)

        # Halfway to the full-altitude threshold: sunk halfway from
        # the level toward deep under the crest (below even low lee
        # terrain), fading with the wave.
        source["render_strength"] = 0.1
        renderer.update(wave_map, weather, settings)
        for pos in self.fake_xp.positions.values():
            self.assertAlmostEqual(pos[1], 500.0)

        source["render_strength"] = 0.01
        renderer.update(wave_map, weather, settings)
        self.assertEqual(len(renderer.instances), 2)
        for pos in self.fake_xp.positions.values():
            self.assertAlmostEqual(pos[1], -1750.0)

    def test_cloud_fades_out_when_its_source_disappears(self):
        renderer = LenticularCloudRenderer()
        settings = Settings()
        settings.lenticular_clouds_enabled = True
        source = _wave_source(1)
        wave_map = _wave_map([source])
        weather = types.SimpleNamespace(
            available=True,
            cloud_layers=[
                {"type": "Stratus", "base_msl_m": 2800.0, "top_msl_m": 3200.0}
            ],
        )

        renderer.update(wave_map, weather, settings)
        self.assertEqual(len(renderer.instances), 2)
        initial_altitudes = {
            pos[1] for pos in self.fake_xp.positions.values()
        }

        wave_map.regional_sources = []
        renderer.update(wave_map, weather, settings)
        self.assertEqual(len(renderer.instances), 0)
        self.assertEqual(len(renderer.fading_instances), 2)
        self.assertEqual(len(self.fake_xp.destroyed), 0)

        for _ in range(10):
            renderer.update(wave_map, weather, settings)

        later_altitudes = {
            pos[1] for pos in self.fake_xp.positions.values()
        }
        self.assertTrue(
            all(
                later < initial
                for later, initial in zip(
                    sorted(later_altitudes), sorted(initial_altitudes)
                )
            )
        )

        for _ in range(130):
            renderer.update(wave_map, weather, settings)

        self.assertEqual(len(renderer.fading_instances), 0)
        self.assertEqual(len(self.fake_xp.destroyed), 2)


    def test_fade_endpoint_is_below_the_terrain_under_each_cloud(self):
        # The sink endpoint follows the sampled terrain under each
        # cloud (not the crest): the first cloud sits over a valley
        # cell, the second has no sampled terrain near it and falls
        # back to deep under the crest.
        renderer = LenticularCloudRenderer()
        settings = Settings()
        settings.lenticular_clouds_enabled = True
        source = {
            "source_id": 1,
            "state": "active",
            "render_strength": 0.1,
            "crest_elevation_msl_m": 1500.0,
            "latitude": 47.0,
            "longitude": 11.0,
            "bearing_degrees": 180.0,
            "east_m": 0.0,
            "north_m": 0.0,
        }
        wave_map = types.SimpleNamespace(
            regional_sources=[source],
            wind_to_bearing_degrees=90.0,
            lenticular_distances=lambda: (3750.0, 8750.0),
            regional_cells={
                (8, 0): {
                    "east_m": 3750.0,
                    "north_m": 0.0,
                    "sample": {"elevation_msl_m": 800.0},
                }
            },
        )
        weather = types.SimpleNamespace(
            available=True,
            cloud_layers=[
                {"type": "Stratus", "base_msl_m": 2800.0, "top_msl_m": 3200.0}
            ],
        )

        renderer.update(wave_map, weather, settings)

        self.assertEqual(len(self.fake_xp.created), 2)
        first_cloud = self.fake_xp.positions[self.fake_xp.created[0]]
        second_cloud = self.fake_xp.positions[self.fake_xp.created[1]]
        # Sink endpoints: 800-500=300 (valley) vs. 1500-3500=-2000;
        # at render 0.1 (halfway) altitudes are 1650 and 500.
        self.assertAlmostEqual(first_cloud[1], 1650.0)
        self.assertAlmostEqual(second_cloud[1], 500.0)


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
        # Sinking out now (not popped): shapes are freed only once
        # the fade completes.
        self.assertEqual(renderer.source_shapes[1], picked)

        for _ in range(60):
            renderer.update(wave_map, None, self.settings)

        self.assertEqual(renderer.fading_instances, {})
        self.assertNotIn(1, renderer.source_shapes)

    def test_sources_pick_independently(self):
        renderer = LenticularCloudRenderer(rng=random.Random(11))
        sources = [_wave_source(i, 47.0 + i) for i in range(1, 6)]

        renderer.update(_wave_map(sources), None, self.settings)

        self.assertEqual(len(renderer.instances), 10)
        self.assertGreater(len(set(renderer.source_shapes.values())), 1)

    def test_shapes_never_repeat_across_live_sources(self):
        class FirstChoice:
            def choice(self, seq):
                return seq[0]

        renderer = LenticularCloudRenderer(rng=FirstChoice())
        weather = types.SimpleNamespace(
            available=True,
            cloud_layers=[
                {"type": "Stratus", "base_msl_m": 2800.0, "top_msl_m": 3200.0}
            ],
        )

        renderer.update(
            _wave_map([_wave_source(1), _wave_source(2)]),
            weather,
            self.settings,
        )

        self.assertEqual(len(renderer.instances), 4)
        first_pair = set(renderer.source_shapes[1])
        second_pair = set(renderer.source_shapes[2])
        self.assertTrue(first_pair.isdisjoint(second_pair))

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


class TestCloudInspectionStack(unittest.TestCase):
    def setUp(self):
        self.fake_xp = FakeLenticularXP()
        patcher = mock.patch("updraft.lenticular_clouds.xp", self.fake_xp)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.settings = Settings()

    def test_cloud_filename_helpers_split_primary_and_secondary(self):
        primary = primary_cloud_filenames()
        secondary = secondary_cloud_filenames()
        self.assertEqual(len(primary), len(LENTICULAR_CLOUD_NAMES))
        self.assertEqual(len(secondary), len(LENTICULAR_CLOUD_NAMES))
        self.assertTrue(all(name.endswith(".obj") for name in primary + secondary))
        self.assertTrue(all("_second" not in name for name in primary))
        self.assertTrue(all("_second" in name for name in secondary))
        self.assertEqual(
            {Path(name).stem.removeprefix("lenticular_") for name in primary},
            set(LENTICULAR_CLOUD_NAMES),
        )
        self.assertEqual(
            {
                Path(name).stem.removeprefix("lenticular_").removesuffix("_second")
                for name in secondary
            },
            set(LENTICULAR_CLOUD_NAMES),
        )

    def test_renders_primary_and_secondary_stacks_at_fixed_spaced_altitudes(self):
        renderer = LenticularCloudRenderer(rng=random.Random(1))
        self.settings.lenticular_clouds_enabled = False
        aircraft = types.SimpleNamespace(
            latitude=47.25,
            longitude=11.35,
            altitude_msl_m=1500.0,
            datarefs_ok=True,
        )
        wave_map = _wave_map([])

        renderer.update(
            wave_map,
            None,
            self.settings,
            aircraft_state=aircraft,
            render_cloud_stack=True,
        )

        primary = primary_cloud_filenames()
        secondary = secondary_cloud_filenames()
        self.assertEqual(
            len(renderer.stack_instances),
            len(primary) + len(secondary),
        )

        primary_positions = [
            self.fake_xp.positions[renderer.stack_instances[name]]
            for name in primary
        ]
        secondary_positions = [
            self.fake_xp.positions[renderer.stack_instances[name]]
            for name in secondary
        ]

        primary_altitudes = sorted(pos[1] for pos in primary_positions)
        secondary_altitudes = sorted(pos[1] for pos in secondary_positions)
        self.assertEqual(primary_altitudes, secondary_altitudes)
        self.assertAlmostEqual(
            primary_altitudes[0],
            1500.0 + LENTICULAR_INSPECTION_BASE_OFFSET_M,
        )
        for lower, upper in zip(primary_altitudes, primary_altitudes[1:]):
            self.assertAlmostEqual(
                upper - lower,
                LENTICULAR_INSPECTION_ALTITUDE_STEP_M,
            )

        # Primary stack sits above initial aircraft position; secondary stack sits east with separation
        for pos in primary_positions:
            self.assertAlmostEqual(pos[0], 11.35 * 100.0)
            self.assertAlmostEqual(pos[2], 47.25 * 100.0)

        expected_secondary_lat, expected_secondary_lon = (
            renderer._offset_location(
                47.25,
                11.35,
                LENTICULAR_INSPECTION_SECONDARY_STACK_EAST_M,
                0.0,
            )
        )
        for pos in secondary_positions:
            self.assertAlmostEqual(pos[0], expected_secondary_lon * 100.0)
            self.assertAlmostEqual(pos[2], expected_secondary_lat * 100.0)
            self.assertGreater(pos[0], 11.35 * 100.0)

        # Climbing the aircraft does not push either stack's altitudes away
        aircraft.altitude_msl_m = 2500.0
        aircraft.latitude = 48.0
        renderer.update(
            wave_map,
            None,
            self.settings,
            aircraft_state=aircraft,
            render_cloud_stack=True,
        )
        new_altitudes = sorted(
            self.fake_xp.positions[renderer.stack_instances[name]][1]
            for name in primary
        )
        self.assertEqual(new_altitudes, primary_altitudes)

    def test_toggling_stack_replaces_and_restores_wave_clouds(self):
        renderer = LenticularCloudRenderer(rng=random.Random(2))
        self.settings.lenticular_clouds_enabled = True
        wave_map = _wave_map([_wave_source(1)])
        aircraft = types.SimpleNamespace(
            latitude=47.0,
            longitude=11.0,
            altitude_msl_m=1000.0,
            datarefs_ok=True,
        )

        renderer.update(
            wave_map,
            None,
            self.settings,
            aircraft_state=aircraft,
            render_cloud_stack=False,
        )
        self.assertEqual(len(renderer.instances), 2)
        self.assertEqual(len(renderer.stack_instances), 0)

        renderer.update(
            wave_map,
            None,
            self.settings,
            aircraft_state=aircraft,
            render_cloud_stack=True,
        )
        self.assertEqual(len(renderer.instances), 0)
        self.assertEqual(
            len(renderer.stack_instances),
            len(primary_cloud_filenames()) + len(secondary_cloud_filenames()),
        )

        renderer.update(
            wave_map,
            None,
            self.settings,
            aircraft_state=aircraft,
            render_cloud_stack=False,
        )
        self.assertEqual(len(renderer.stack_instances), 0)
        self.assertEqual(len(renderer.instances), 2)

    def test_debug_ui_checkbox_label_and_toggle(self):
        panel = ControlPanel()
        self.assertFalse(panel.render_cloud_stack)

        fake_imgui = mock.MagicMock()
        fake_imgui.checkbox.return_value = (True, True)
        fake_imgui.get_content_region_available_width.return_value = 428.0
        fake_imgui.calc_text_size.side_effect = lambda text: (
            types.SimpleNamespace(x=7.0 * len(text))
        )
        thermal_map = types.SimpleNamespace(candidates=[], message="ok")
        wave_map = types.SimpleNamespace(
            altitude_factor=1.0,
            wind_to_bearing_degrees=None,
            wind_sample_label="",
            wind_speed_mps=0.0,
            regional_sources=[],
            status="idle",
            message="ok",
        )
        force_backend = types.SimpleNamespace(
            available=True,
            message="ok",
            last_normal_force_n=0.0,
            last_axial_force_n=0.0,
            last_roll_moment_nm=0.0,
            active_candidate_key=None,
            last_wave_normal_force_n=0.0,
            last_wave_axial_force_n=0.0,
            wave_active_zone_kind="None",
        )
        renderer = types.SimpleNamespace(
            message="Cloud inspection stack active: 11 primary variants.",
            stack_layout=[("lenticular_chain.obj", 1600.0)],
        )

        with mock.patch("updraft.ui.imgui", fake_imgui):
            panel.draw_debug(
                thermal_map,
                wave_map,
                force_backend,
                renderer,
            )

        fake_imgui.checkbox.assert_called_once_with(
            "Render cloud stack for inspection",
            False,
        )
        self.assertTrue(panel.render_cloud_stack)

    def test_debug_ui_never_draws_text_wider_than_the_window(self):
        panel = ControlPanel()
        panel.render_cloud_stack = True
        fake_imgui = mock.MagicMock()
        fake_imgui.checkbox.return_value = (True, True)
        fake_imgui.get_content_region_available_width.return_value = 428.0
        fake_imgui.calc_text_size.side_effect = lambda text: (
            types.SimpleNamespace(x=7.0 * len(text))
        )
        thermal_map = types.SimpleNamespace(candidates=[], message="ok")
        wave_map = types.SimpleNamespace(
            altitude_factor=1.0,
            wind_to_bearing_degrees=None,
            wind_sample_label="",
            wind_speed_mps=0.0,
            regional_sources=[],
            status="idle",
            message="ok",
        )
        force_backend = types.SimpleNamespace(
            available=True,
            message="x" * 200,
            last_normal_force_n=0.0,
            last_axial_force_n=0.0,
            last_roll_moment_nm=0.0,
            active_candidate_key=None,
            last_wave_normal_force_n=0.0,
            last_wave_axial_force_n=0.0,
            wave_active_zone_kind="None",
        )
        renderer = types.SimpleNamespace(
            message="ok",
            stack_layout=[("lenticular_" + "very_long_" * 12 + ".obj", 1600.0)],
        )

        with mock.patch("updraft.ui.imgui", fake_imgui):
            panel.draw_debug(thermal_map, wave_map, force_backend, renderer)

        # text() and text_colored() do not wrap; the rest wrap themselves.
        for call in fake_imgui.text.call_args_list:
            self.assertLessEqual(7.0 * len(call.args[0]), 428.0)
        for call in fake_imgui.text_colored.call_args_list:
            self.assertLessEqual(7.0 * len(call.args[0]), 428.0)


class TestPythonInterface(unittest.TestCase):
    def test_lifecycle_and_subsystem_isolation(self):
        fake_xp = mock.MagicMock()
        fake_xp.findDataRef.return_value = 1
        fake_xp.getDataf.return_value = 0.0
        fake_xp.getDatad.return_value = 0.0
        fake_xp.getDatai.return_value = 0
        fake_xp.createProbe.return_value = "probe"
        fake_xp.getWeatherAtLocation.return_value = None
        fake_xp.getScreenBoundsGlobal.return_value = (0, 1080, 1920, 0)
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


class TestLiftHeatDisplay(unittest.TestCase):
    def inputs(self):
        thermal = {
            "status": "Eligible",
            "relative_east_m": 2500.0,
            "relative_north_m": 0.0,
            "core_radius_m": 400.0,
            "sink_ring_inner_radius_m": 540.0,
            "sink_ring_outer_radius_m": 900.0,
            "lifecycle_factor": 1.0,
            "thermal_height_agl_m": 100.0,
            "max_height_agl_m": 2000.0,
        }
        return (
            types.SimpleNamespace(candidates=[thermal]),
            types.SimpleNamespace(wave_bands=[], rotor_zones=[], altitude_factor=1.0),
            Settings(),
            types.SimpleNamespace(agl_m=500.0),
        )

    def draw(self, dev_mode):
        panel = ControlPanel()
        panel.dev_mode = dev_mode
        fake_imgui = mock.MagicMock()
        draw_list = mock.MagicMock()
        thermal_map, wave_map, settings, aircraft = self.inputs()

        with mock.patch("updraft.ui.imgui", fake_imgui):
            if dev_mode:
                panel.draw_thermal_candidates(
                    draw_list, 0.0, 0.0, 444.0, 222.0, 222.0, 0.05,
                    thermal_map, 0.0, 0,
                )
            else:
                panel.draw_lift_heat(
                    draw_list, 222.0, 222.0, 0.05, thermal_map, wave_map,
                    settings, aircraft, 0.0,
                )

        return draw_list, fake_imgui

    def test_heat_view_draws_cells_not_circles_or_labels(self):
        draw_list, _ = self.draw(False)
        self.assertTrue(draw_list.add_quad_filled.called)
        draw_list.add_circle.assert_not_called()
        draw_list.add_text.assert_not_called()

    def test_lift_is_warm_and_sink_is_blue(self):
        panel = ControlPanel()
        self.assertEqual(panel.lift_heat_colour(0.0), (1.0, 0.9, 0.25))
        warm = panel.lift_heat_colour(1.0)
        self.assertGreater(warm[0], 0.9)
        self.assertLess(warm[2], 0.2)
        self.assertGreater(panel.SINK_HEAT_COLOUR[2], panel.SINK_HEAT_COLOUR[0])

    def test_developer_view_keeps_circles_and_labels(self):
        draw_list, _ = self.draw(True)
        self.assertTrue(draw_list.add_circle.called)
        self.assertTrue(draw_list.add_text.called)


class TestWaveShapeDisplay(unittest.TestCase):
    def _band(self, shape=None):
        band = {
            "kind": "Lift",
            "strength": 1.0,
            "center_relative_east_m": 0.0,
            "center_relative_north_m": 0.0,
            "bearing_degrees": 0.0,
            "half_length_m": 3000.0,
            "half_width_m": 1000.0,
        }
        if shape is not None:
            band["shape"] = shape
        return band

    def _draw(self, bands):
        panel = ControlPanel()
        draw_list = mock.MagicMock()
        wave_map = types.SimpleNamespace(
            wave_bands=bands, rotor_zones=[], altitude_factor=1.0
        )

        with mock.patch("updraft.ui.imgui", mock.MagicMock()):
            panel.draw_wave_geometry(
                draw_list, 0.0, 0.0, 0.05, wave_map, 0.0
            )

        return draw_list

    def test_shaped_band_draws_station_outline_not_box(self):
        shape = (
            (-3000.0, 0.0, 0.25),
            (0.0, 900.0, 1.0),
            (3000.0, 0.0, 0.25),
        )
        draw_list = self._draw([self._band(shape)])

        # Upper edge stations plus lower edge stations, closed: one
        # segment per outline vertex, not the box's four.
        self.assertEqual(draw_list.add_line.call_count, 2 * len(shape))

    def test_shapeless_band_keeps_box_outline(self):
        draw_list = self._draw([self._band()])

        self.assertEqual(draw_list.add_line.call_count, 4)
