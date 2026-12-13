import copy
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

if "XPPython3" not in sys.modules:
    _xp_pkg = types.ModuleType("XPPython3")
    _xp_pkg.xp = mock.MagicMock()
    sys.modules["XPPython3"] = _xp_pkg

from test_thermal_map import StubRadar, StubTerrain, make_weather
from updraft import thermal_datarefs
from updraft.force_backend import ForceBackend
from updraft.settings import Settings
from updraft.thermal_datarefs import (
    FLOAT_ARRAYS,
    MAX_THERMALS,
    ThermalDatarefs,
    stable_id,
)
from updraft.thermal_map import ThermalMap


class FakeXP:
    def __init__(self):
        self.registered = {}
        self.unregistered = []

    def registerDataAccessor(self, name, **kwargs):
        self.registered[name] = kwargs
        return name

    def unregisterDataAccessor(self, accessor):
        self.unregistered.append(accessor)

    def read_int(self, name):
        kwargs = self.registered[name]
        return kwargs["readInt"](kwargs.get("readRefCon"))

    def read_array(self, name, offset=0, count=MAX_THERMALS):
        kwargs = self.registered[name]
        callback = kwargs.get("readFloatArray") or kwargs["readIntArray"]
        values = []
        returned = callback(kwargs.get("readRefCon"), values, offset, count)
        assert returned == len(values)
        return values

    def array_size(self, name):
        kwargs = self.registered[name]
        callback = kwargs.get("readFloatArray") or kwargs["readIntArray"]
        return callback(kwargs.get("readRefCon"), None, 0, 0)


def cloud_thermal_map():
    tmap = ThermalMap()
    settings = Settings()
    settings.cloud_thermal_coverage = 1.0
    weather = make_weather()
    radar = StubRadar(
        cells=[
            {
                "latitude": 47.005,
                "longitude": 11.005,
                "base_msl_m": 1800.0,
                "top_msl_m": 2900.0,
                "cloud_ratio": 0.65,
                "precipitation_ratio": 0.0,
            }
        ]
    )
    tmap.update(47.0, 11.0, 1200.0, StubTerrain(), weather, settings, 0.25, radar)
    return tmap, weather, settings


class TestThermalDatarefs(unittest.TestCase):
    def setUp(self):
        self.fake_xp = FakeXP()
        patcher = mock.patch.object(thermal_datarefs, "xp", self.fake_xp)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.datarefs = ThermalDatarefs()
        self.datarefs.register()

    def read(self, name, **kwargs):
        return self.fake_xp.read_array("updraft/thermals/" + name, **kwargs)

    def test_registers_the_documented_read_only_datarefs(self):
        expected = {"version", "count", "id", *FLOAT_ARRAYS}

        self.assertEqual(
            set(self.fake_xp.registered),
            {"updraft/thermals/" + name for name in expected},
        )
        for kwargs in self.fake_xp.registered.values():
            self.assertEqual(kwargs["writable"], 0)
            self.assertFalse(any(key.startswith("write") for key in kwargs))
        self.assertEqual(self.fake_xp.read_int("updraft/thermals/version"), 1)
        self.assertEqual(self.fake_xp.read_int("updraft/thermals/count"), 0)

    def test_register_twice_and_unregister(self):
        count = len(self.fake_xp.registered)
        self.datarefs.register()
        self.assertEqual(len(self.datarefs.accessors), count)

        self.datarefs.unregister()

        self.assertEqual(len(self.fake_xp.unregistered), count)
        self.assertEqual(self.datarefs.accessors, [])

    def test_arrays_report_size_and_honour_offset_and_count(self):
        for name in ("id", *FLOAT_ARRAYS):
            self.assertEqual(
                self.fake_xp.array_size("updraft/thermals/" + name),
                MAX_THERMALS,
            )

        self.datarefs.floats["strength"][:] = [float(i) for i in range(8)]

        self.assertEqual(self.read("strength", offset=2, count=3), [2.0, 3.0, 4.0])
        self.assertEqual(self.read("strength", offset=6, count=8), [6.0, 7.0])

    def test_publishes_thermal_position_strength_and_profile(self):
        tmap, weather, settings = cloud_thermal_map()
        candidate = min(tmap.candidates, key=lambda c: c["distance_m"])

        self.datarefs.publish(tmap, weather, settings)

        self.assertEqual(
            self.fake_xp.read_int("updraft/thermals/count"),
            min(MAX_THERMALS, len(tmap.candidates)),
        )
        self.assertAlmostEqual(self.read("lat")[0], candidate["base_latitude"], places=4)
        self.assertAlmostEqual(self.read("lon")[0], candidate["base_longitude"], places=4)
        self.assertEqual(self.read("ground_msl_m")[0], candidate["terrain_elevation_msl_m"])
        self.assertAlmostEqual(
            self.read("strength")[0],
            candidate["lifecycle_factor"]
            * candidate["environment_factor"]
            * candidate["fade_factor"],
        )
        self.assertEqual(
            self.read("top_agl_m")[0],
            min(candidate["cloud_base_agl_m"], candidate["max_height_agl_m"]),
        )
        self.assertEqual(self.read("core_radius_m")[0], candidate["base_core_radius_m"])
        self.assertGreater(self.read("core_radius_top_m")[0], self.read("core_radius_m")[0])

    def test_core_lift_is_the_air_speed_at_the_core_centre(self):
        tmap, weather, settings = cloud_thermal_map()
        tmap.candidates = [min(tmap.candidates, key=lambda c: c["distance_m"])]
        candidate = tmap.candidates[0]
        self.assertEqual(candidate["status"], "Eligible")

        self.datarefs.publish(tmap, weather, settings)
        published = self.read("core_lift_mps")[0]

        self.assertGreater(published, 0.0)
        self.assertLessEqual(published, settings.thermal_strength_mps * 2.5)

        # Same figure the force backend applies in the middle of the core.
        centred = dict(candidate, distance_m=0.0)
        backend = ForceBackend()
        effect = backend.find_effect(
            types.SimpleNamespace(
                roll_degrees=0.0,
                true_heading_degrees=0.0,
                true_airspeed_mps=25.0,
            ),
            types.SimpleNamespace(candidates=[centred]),
            settings,
        )
        self.assertAlmostEqual(published, effect["strength_mps"], places=6)

        # It follows the strength setting.
        settings.thermal_strength_mps *= 2.0
        self.datarefs.publish(tmap, weather, settings)
        self.assertAlmostEqual(self.read("core_lift_mps")[0], 2.0 * published)

    def test_core_lift_is_zero_for_a_rejected_thermal(self):
        tmap, weather, settings = cloud_thermal_map()
        tmap.candidates = [min(tmap.candidates, key=lambda c: c["distance_m"])]
        tmap.candidates[0]["status"] = "Rejected: overcast sky"

        self.datarefs.publish(tmap, weather, settings)

        self.assertEqual(self.read("core_lift_mps"), [0.0] * MAX_THERMALS)

    def test_ids_are_stable_unique_positive_and_follow_the_thermal(self):
        tmap, weather, settings = cloud_thermal_map()
        first = copy.deepcopy(tmap.candidates[0])
        second = copy.deepcopy(first)
        second["key"] = "other"
        second["distance_m"] = first["distance_m"] + 500.0
        tmap.candidates = [second, first]

        self.datarefs.publish(tmap, weather, settings)
        ids = self.read("id")

        self.assertEqual(ids[:2], [stable_id(first["key"]), stable_id("other")])
        self.assertNotEqual(ids[0], ids[1])
        self.assertTrue(all(0 < value <= 0x7FFFFFFF for value in ids[:2]))
        self.assertEqual(stable_id(first["key"]), stable_id(first["key"]))

    def test_nearest_first_and_capped_at_eight(self):
        tmap, weather, settings = cloud_thermal_map()
        template = tmap.candidates[0]
        tmap.candidates = []
        for index in range(12):
            candidate = copy.deepcopy(template)
            candidate["key"] = f"thermal-{index}"
            candidate["distance_m"] = 5000.0 - index * 100.0
            tmap.candidates.append(candidate)

        self.datarefs.publish(tmap, weather, settings)

        self.assertEqual(self.fake_xp.read_int("updraft/thermals/count"), MAX_THERMALS)
        self.assertEqual(
            self.read("id"),
            [stable_id(f"thermal-{index}") for index in range(11, 3, -1)],
        )

    def test_rejected_thermal_is_listed_with_zero_strength(self):
        tmap, weather, settings = cloud_thermal_map()
        tmap.candidates = [min(tmap.candidates, key=lambda c: c["distance_m"])]
        tmap.candidates[0]["status"] = "Rejected: overcast sky"

        self.datarefs.publish(tmap, weather, settings)

        self.assertEqual(self.fake_xp.read_int("updraft/thermals/count"), 1)
        self.assertEqual(self.read("strength")[0], 0.0)
        self.assertEqual(self.read("strength")[1:], [0.0] * 7)

    def test_disabled_thermals_and_removed_candidates_clear_everything(self):
        tmap, weather, settings = cloud_thermal_map()
        self.datarefs.publish(tmap, weather, settings)
        self.assertGreater(self.fake_xp.read_int("updraft/thermals/count"), 0)

        settings.thermals_enabled = False
        self.datarefs.publish(tmap, weather, settings)
        self.assertEqual(self.fake_xp.read_int("updraft/thermals/count"), 0)
        self.assertEqual(self.read("strength"), [0.0] * MAX_THERMALS)
        self.assertEqual(self.read("id"), [0] * MAX_THERMALS)

        settings.thermals_enabled = True
        self.datarefs.publish(tmap, weather, settings)
        settings.master_enabled = False
        self.datarefs.publish(tmap, weather, settings)
        self.assertEqual(self.fake_xp.read_int("updraft/thermals/count"), 0)

        settings.master_enabled = True
        self.datarefs.publish(tmap, weather, settings)
        tmap.candidates = []
        self.datarefs.publish(tmap, weather, settings)
        self.assertEqual(self.fake_xp.read_int("updraft/thermals/count"), 0)

    def test_clear_zeroes_the_published_state(self):
        tmap, weather, settings = cloud_thermal_map()
        self.datarefs.publish(tmap, weather, settings)

        self.datarefs.clear()

        self.assertEqual(self.fake_xp.read_int("updraft/thermals/count"), 0)
        self.assertEqual(self.read("top_agl_m"), [0.0] * MAX_THERMALS)


class TestSoaringProfile(unittest.TestCase):
    def candidate(self, top_agl_m, cloud_base_agl_m=None):
        candidate = {
            "max_height_agl_m": top_agl_m,
            "terrain_elevation_msl_m": 500.0,
            "base_core_radius_m": 200.0,
            "base_sink_ring_inner_radius_m": 270.0,
            "base_sink_ring_outer_radius_m": 450.0,
        }
        if cloud_base_agl_m is not None:
            candidate["cloud_base_agl_m"] = cloud_base_agl_m
        return candidate

    def test_drift_follows_the_published_leaning_rule_at_every_height(self):
        tmap = ThermalMap()

        for wind_mps in (0.0, 4.0, 8.0, 10.0, 20.0, 35.0):
            for top_agl_m in (300.0, 800.0, 2200.0):
                weather = make_weather(
                    wind_speed_mps=wind_mps,
                    wind_direction_degrees=225.0,
                )
                candidate = self.candidate(top_agl_m)
                profile = tmap.soaring_profile(candidate, weather)

                for height in range(0, int(top_agl_m) + 1, 50):
                    east, north, _, _ = tmap._drift_offset(
                        500.0, 500.0 + height, weather
                    )
                    fraction = min(1.0, height / profile["drift_full_height_agl_m"])

                    self.assertAlmostEqual(
                        east, profile["drift_east_m"] * fraction, places=6,
                        msg=f"wind {wind_mps} top {top_agl_m} h {height}",
                    )
                    self.assertAlmostEqual(
                        north, profile["drift_north_m"] * fraction, places=6,
                        msg=f"wind {wind_mps} top {top_agl_m} h {height}",
                    )

    def test_drift_saturation_height_depends_on_wind(self):
        tmap = ThermalMap()

        self.assertEqual(
            tmap.drift_saturation_height_m(make_weather(wind_speed_mps=5.0)),
            360.0,
        )
        self.assertAlmostEqual(
            tmap.drift_saturation_height_m(make_weather(wind_speed_mps=20.0)),
            150.0,
        )
        self.assertEqual(
            tmap.drift_saturation_height_m(make_weather(wind_speed_mps=0.0)),
            360.0,
        )
        self.assertEqual(
            tmap.drift_saturation_height_m(make_weather(available=False)),
            360.0,
        )

    def test_drift_is_downwind_and_zero_without_weather(self):
        tmap = ThermalMap()
        profile = tmap.soaring_profile(
            self.candidate(1500.0),
            make_weather(wind_direction_degrees=270.0, wind_speed_mps=6.0),
        )
        self.assertGreater(profile["drift_east_m"], 0.0)
        self.assertAlmostEqual(profile["drift_north_m"], 0.0, places=3)

        profile = tmap.soaring_profile(
            self.candidate(1500.0), make_weather(available=False)
        )
        self.assertEqual(profile["drift_east_m"], 0.0)
        self.assertEqual(profile["drift_north_m"], 0.0)

    def test_core_radius_grows_linearly_to_the_top(self):
        tmap = ThermalMap()
        weather = make_weather()
        candidate = self.candidate(1500.0)
        profile = tmap.soaring_profile(candidate, weather)

        for height in (0.0, 300.0, 750.0, 1500.0):
            expected = profile["core_radius_m"] + (
                profile["core_radius_top_m"] - profile["core_radius_m"]
            ) * min(1.0, height / profile["top_agl_m"])
            actual = tmap._geometry_at_height(candidate, height, 1500.0)[0]
            self.assertAlmostEqual(actual, expected)

    def test_cloud_thermal_soars_only_up_to_cloud_base(self):
        tmap = ThermalMap()
        profile = tmap.soaring_profile(
            self.candidate(4000.0, cloud_base_agl_m=1300.0), make_weather()
        )

        self.assertEqual(profile["top_agl_m"], 1300.0)
        self.assertLessEqual(profile["drift_full_height_agl_m"], 1300.0)


if __name__ == "__main__":
    unittest.main()
