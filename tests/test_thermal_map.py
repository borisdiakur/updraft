import math
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from updraft.constants import (
    CLOUD_THERMAL_BASE_NONE_AGL_M,
    CLOUD_THERMAL_MAX_PRECIPITATION,
    CLOUD_THERMAL_SOURCE_HOLD_SECONDS,
    THERMAL_CANDIDATE_FADE_SECONDS,
    THERMAL_DRIFT_MAX_DISTANCE_M,
    THERMAL_ENVIRONMENT_CONFIRM_SECONDS,
    THERMAL_ENVIRONMENT_FADE_SECONDS,
    THERMAL_OVERCAST_COVERAGE_PERCENT,
    THERMAL_PLACEMENT_TRANSITION_SECONDS,
)
from updraft.settings import Settings
from updraft.thermal_map import ThermalMap, core_lift_factor, thermal_intensity


def make_weather(**overrides):
    weather = types.SimpleNamespace(
        available=True,
        solar_available=True,
        solar_elevation_degrees=45.0,
        solar_azimuth_degrees=180.0,
        wind_speed_mps=5.0,
        wind_direction_degrees=270.0,
        temperature_c=20.0,
        surface_temperature_c=24.0,
        dewpoint_c=10.0,
        ground_msl_m=500.0,
        precipitation_on_aircraft_ratio=0.0,
        cloud_layers=[
            {
                "type": "Cumulus",
                "coverage_percent": 30.0,
                "base_msl_m": 1800.0,
                "top_msl_m": 2800.0,
            }
        ],
    )
    for k, v in overrides.items():
        setattr(weather, k, v)
    return weather


class StubTerrain:
    def __init__(self, available=True, elevation_msl_m=500.0, is_wet=False):
        self.available = available
        self.elevation_msl_m = elevation_msl_m
        self.is_wet = is_wet

    def sample_location(self, _lat, _lon, _alt):
        return {
            "elevation_msl_m": self.elevation_msl_m,
            "normal_x": 0.0,
            "normal_y": 1.0,
            "normal_z": 0.0,
            "is_wet": self.is_wet,
        }


class StubRadar:
    def __init__(self, cells=None, lat=47.0, lon=11.0):
        self.available = bool(cells)
        self.latitude = lat
        self.longitude = lon
        self.revision = 1
        self._cells = cells or []

    def fresh_cells(self):
        return self._cells

    def distance_m(self, lat_a, lon_a, lat_b, lon_b):
        north = (lat_b - lat_a) * 111320.0
        east = (lon_b - lon_a) * 111320.0 * math.cos(math.radians(lat_a))
        return math.hypot(north, east)

    def cloud_above(self, _lat, _lon, alt_msl_m):
        if not self._cells:
            return None
        above = self._cells[0]["base_msl_m"] - alt_msl_m
        return above if above > 0.0 else None

    def sample_at(self, lat, lon):
        for cell in self._cells:
            if self.distance_m(lat, lon, cell["latitude"], cell["longitude"]) <= 2500.0:
                return cell
        return None


class TestCoreLiftFactor(unittest.TestCase):
    def test_profile_center_radius_and_outside(self):
        self.assertEqual(core_lift_factor(0.0, 200.0, 150.0), 1.0)
        self.assertAlmostEqual(core_lift_factor(200.0, 200.0, 150.0), 0.0)
        self.assertEqual(core_lift_factor(250.0, 200.0, 150.0), 0.0)
        self.assertEqual(core_lift_factor(0.0, 0.0, 0.0), 0.0)
        self.assertAlmostEqual(core_lift_factor(100.0, 200.0, 180.0), 2.0 ** (-0.25))


class TestThermalMap(unittest.TestCase):
    def test_cloud_signature_filtering(self):
        tmap = ThermalMap()
        settings = Settings()
        weather = make_weather()

        cumulus_cell = {
            "base_msl_m": 1800.0,
            "top_msl_m": 2800.0,
            "cloud_ratio": 0.45,
            "precipitation_ratio": 0.0,
        }
        sig = tmap._cloud_signature(cumulus_cell, weather, settings)
        self.assertIsNotNone(sig)
        self.assertEqual(sig["cloud_type"], "Cumulus")

        cirrus_weather = make_weather(
            cloud_layers=[
                {
                    "type": "Cirrus",
                    "coverage_percent": 50.0,
                    "base_msl_m": 1800.0,
                    "top_msl_m": 2800.0,
                }
            ]
        )
        self.assertIsNone(tmap._cloud_signature(cumulus_cell, cirrus_weather, settings))

        high_cell = dict(
            cumulus_cell,
            base_msl_m=weather.ground_msl_m + CLOUD_THERMAL_BASE_NONE_AGL_M + 100.0,
            top_msl_m=weather.ground_msl_m + CLOUD_THERMAL_BASE_NONE_AGL_M + 800.0,
        )
        self.assertIsNone(tmap._cloud_signature(high_cell, weather, settings))

        cb_weather = make_weather(
            cloud_layers=[
                {
                    "type": "Cumulonimbus",
                    "coverage_percent": 40.0,
                    "base_msl_m": 1800.0,
                    "top_msl_m": 9000.0,
                }
            ]
        )
        settings.cloud_thermal_storms_enabled = False
        self.assertIsNone(tmap._cloud_signature(cumulus_cell, cb_weather, settings))
        settings.cloud_thermal_storms_enabled = True
        cb_sig = tmap._cloud_signature(cumulus_cell, cb_weather, settings)
        self.assertIsNotNone(cb_sig)
        self.assertTrue(cb_sig["storm"])

    def test_stratus_allowed_only_when_convective_and_not_overcast(self):
        tmap = ThermalMap()
        settings = Settings()
        cell = {
            "base_msl_m": 1400.0,
            "top_msl_m": 2200.0,
            "cloud_ratio": 0.40,
            "precipitation_ratio": 0.0,
        }
        scattered = make_weather(
            cloud_layers=[
                {
                    "type": "Stratus",
                    "coverage_percent": 35.0,
                    "base_msl_m": 1400.0,
                    "top_msl_m": 2200.0,
                }
            ]
        )
        self.assertIsNotNone(tmap._cloud_signature(cell, scattered, settings))

        overcast = make_weather(
            cloud_layers=[
                {
                    "type": "Stratus",
                    "coverage_percent": THERMAL_OVERCAST_COVERAGE_PERCENT,
                    "base_msl_m": 1400.0,
                    "top_msl_m": 2200.0,
                }
            ]
        )
        self.assertIsNone(tmap._cloud_signature(cell, overcast, settings))

    def test_stable_source_holds_cloud_mode_against_brief_drop(self):
        tmap = ThermalMap()
        self.assertEqual(tmap._stable_source("cloud", 0.25), "cloud")
        tmap.source = "cloud"
        self.assertEqual(
            tmap._stable_source("terrain", CLOUD_THERMAL_SOURCE_HOLD_SECONDS / 2.0),
            "cloud",
        )
        self.assertEqual(
            tmap._stable_source("terrain", CLOUD_THERMAL_SOURCE_HOLD_SECONDS),
            "terrain",
        )

    def test_automatic_rejection_and_heating_and_sky_factors(self):
        tmap = ThermalMap()
        settings = Settings()

        self.assertEqual(
            tmap._automatic_rejection(make_weather(solar_elevation_degrees=2.0), settings),
            "Rejected: sun below thermal threshold",
        )
        # The thermal gate uses the shared precipitation threshold
        # (CLOUD_THERMAL_MAX_PRECIPITATION), not a tighter 0.05: 0.20
        # passes, anything above 0.35 rejects.
        self.assertIsNone(
            tmap._automatic_rejection(
                make_weather(
                    precipitation_on_aircraft_ratio=(
                        CLOUD_THERMAL_MAX_PRECIPITATION - 0.05
                    )
                ),
                settings,
            )
        )
        self.assertEqual(
            tmap._automatic_rejection(
                make_weather(
                    precipitation_on_aircraft_ratio=(
                        CLOUD_THERMAL_MAX_PRECIPITATION + 0.05
                    )
                ),
                settings,
            ),
            "Rejected: precipitation",
        )

        cool_low = make_weather(solar_elevation_degrees=10.0, surface_temperature_c=5.0)
        warm_high = make_weather(solar_elevation_degrees=45.0, surface_temperature_c=28.0)
        self.assertGreater(tmap._heating_factor(warm_high), tmap._heating_factor(cool_low))

        clear_sky = make_weather(cloud_layers=[])
        cirrus_sky = make_weather(
            cloud_layers=[{"type": "Cirrus", "coverage_percent": 80.0}]
        )
        thick_stratus = make_weather(
            cloud_layers=[{"type": "Stratus", "coverage_percent": 90.0}]
        )
        self.assertEqual(tmap._sky_factor(clear_sky), 1.0)
        self.assertGreater(tmap._sky_factor(cirrus_sky), 0.5)
        self.assertEqual(tmap._sky_factor(thick_stratus), 0.0)

    def test_drift_offset_moves_downwind_and_caps_distance(self):
        tmap = ThermalMap()
        weather = make_weather(wind_direction_degrees=270.0, wind_speed_mps=20.0)
        east, north, dist, height = tmap._drift_offset(500.0, 2500.0, weather)
        self.assertGreater(east, 0.0)
        self.assertAlmostEqual(north, 0.0, places=3)
        self.assertEqual(height, 2000.0)
        self.assertLessEqual(dist, THERMAL_DRIFT_MAX_DISTANCE_M)

    def test_end_to_end_cloud_and_blue_thermal_updates(self):
        tmap = ThermalMap()
        settings = Settings()
        settings.cloud_thermal_coverage = 1.0
        weather = make_weather()
        terrain = StubTerrain()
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

        tmap.update(47.0, 11.0, 1200.0, terrain, weather, settings, 0.25, radar)
        self.assertEqual(tmap.source, "cloud")
        self.assertTrue(tmap.candidates)
        self.assertTrue(all(c["status"] == "Eligible" for c in tmap.candidates))

        # Blue thermal fallback when cloud thermals disabled
        settings.cloud_thermals_enabled = False
        tmap_blue = ThermalMap()
        for _ in range(120):
            tmap_blue.update(47.0, 11.0, 1200.0, terrain, weather, settings, 0.25, None)
            if tmap_blue.scan_generation_complete:
                break
        self.assertTrue(tmap_blue.scan_generation_complete)
        self.assertEqual(tmap_blue.source, "terrain")
        self.assertTrue(tmap_blue.candidates)


if __name__ == "__main__":
    unittest.main()


class TestRainedOn(unittest.TestCase):
    def radar(self, precipitation, available=True):
        return types.SimpleNamespace(
            available=available,
            sample_at=lambda lat, lon: {"precipitation_ratio": precipitation},
        )

    def test_rain_on_radar_blocks_terrain_thermals(self):
        thermal_map = ThermalMap()
        self.assertTrue(thermal_map._rained_on(0.0, 0.0, self.radar(0.5)))
        self.assertFalse(thermal_map._rained_on(0.0, 0.0, self.radar(0.0)))

    def test_no_radar_data_never_blocks(self):
        thermal_map = ThermalMap()
        self.assertFalse(thermal_map._rained_on(0.0, 0.0, None))
        self.assertFalse(
            thermal_map._rained_on(0.0, 0.0, self.radar(0.9, available=False))
        )


def cloud_cell(east_m, north_m, ratio=0.8, base=1800.0, top=2900.0):
    return {
        "latitude": 47.0 + north_m / 111320.0,
        "longitude": 11.0 + east_m / (111320.0 * math.cos(math.radians(47.0))),
        "base_msl_m": base,
        "top_msl_m": top,
        "cloud_ratio": ratio,
        "precipitation_ratio": 0.0,
    }


class NarrowRadar(StubRadar):
    def sample_at(self, lat, lon):
        for cell in self._cells:
            if self.distance_m(lat, lon, cell["latitude"], cell["longitude"]) <= 600.0:
                return cell
        return None


class TestCloudShadeAndLifecycle(unittest.TestCase):
    def setUp(self):
        self.tmap = ThermalMap()
        self.tmap._reference_latitude_degrees = 47.0
        self.tmap._reference_longitude_degrees = 11.0

    def test_shadow_falls_away_from_the_sun(self):
        # Sun due south at 45 deg, base 1300 m AGL: the shadow lies
        # 1300 m north of the cloud; the ground under the cloud is lit.
        weather = make_weather(wind_speed_mps=0.0)
        radar = NarrowRadar(cells=[cloud_cell(0.0, -1300.0)])
        shaded = self.tmap._ground_shade(0.0, 0.0, 1300.0, weather, radar)
        lit = self.tmap._ground_shade(0.0, -1300.0, 1300.0, weather, radar)
        self.assertGreater(shaded, 0.5)
        self.assertEqual(lit, 0.0)

    def test_ground_stays_cool_upwind_of_the_cloud(self):
        # Wind from the west carries the cloud east, so the cloud now at
        # x=+2000 shaded x=0 about 200 s ago.
        weather = make_weather(wind_speed_mps=10.0, wind_direction_degrees=270.0)
        radar = NarrowRadar(cells=[cloud_cell(2000.0, -1300.0)])
        trail = self.tmap._ground_shade(0.0, 0.0, 1300.0, weather, radar)
        ahead = self.tmap._ground_shade(-3000.0, 0.0, 1300.0, weather, radar)
        self.assertGreater(trail, 0.0)
        self.assertEqual(ahead, 0.0)

    def test_windward_edge_favoured_only_in_strong_wind(self):
        radar = NarrowRadar(cells=[cloud_cell(1500.0, 0.0)])
        strong = make_weather(wind_speed_mps=10.0, wind_direction_degrees=270.0)
        light = make_weather(wind_speed_mps=1.0, wind_direction_degrees=270.0)
        windward = self.tmap._windward_bias(500.0, 0.0, strong, radar)
        lee = self.tmap._windward_bias(2500.0, 0.0, strong, radar)
        self.assertGreater(windward, 1.0)
        self.assertLess(lee, 1.0)
        self.assertEqual(self.tmap._windward_bias(500.0, 0.0, light, radar), 1.0)

    def test_thermals_under_one_cloud_share_its_lifecycle(self):
        settings = Settings()
        settings.cloud_thermal_coverage = 1.0
        weather = make_weather(wind_speed_mps=0.0)
        radar = StubRadar(cells=[cloud_cell(0.0, 0.0, ratio=0.9)])
        self.tmap.update(
            47.0, 11.0, 1200.0, StubTerrain(), weather, settings, 0.25, radar
        )
        cores = self.tmap.candidates
        self.assertGreater(len(cores), 3)
        self.assertEqual(len({c["cloud_id"] for c in cores}), 1)
        self.assertEqual(len({c["lifecycle_phase"] for c in cores}), 1)
        floor = 0.25 * (1.0 - 0.25)
        self.assertTrue(all(c["lifecycle_factor"] >= floor - 1e-9 for c in cores))

    def test_cloud_keeps_identity_while_drifting(self):
        settings = Settings()
        settings.cloud_thermal_coverage = 1.0
        weather = make_weather(wind_speed_mps=8.0, wind_direction_degrees=270.0)
        east = 0.0
        ids = []

        for _ in range(4):
            radar = StubRadar(cells=[cloud_cell(east, 0.0, ratio=0.9)])
            radar.revision += len(ids)
            self.tmap.update(
                47.0, 11.0, 1200.0, StubTerrain(), weather, settings, 10.0, radar
            )
            self.tmap._cloud_derive_seconds = 10.0
            ids.append({c["cloud_id"] for c in self.tmap.candidates})
            east += 80.0

        self.assertTrue(all(len(i) == 1 for i in ids))
        self.assertEqual(len(set.union(*ids)), 1)


class TestTerrainRefresh(unittest.TestCase):
    def test_terrain_thermals_follow_time_and_shade_between_scans(self):
        tmap = ThermalMap()
        settings = Settings()
        settings.cloud_thermals_enabled = False
        weather = make_weather(wind_speed_mps=0.0)
        terrain = StubTerrain()

        for _ in range(120):
            tmap.update(47.0, 11.0, 1200.0, terrain, weather, settings, 0.25, None)
            if tmap.scan_generation_complete and tmap.candidates:
                break

        candidate = tmap.candidates[0]
        key = candidate["key"]
        before = candidate["lifecycle_seconds"], candidate["placement_quality"]
        cell = tmap.opportunity_cells[key]
        radar = NarrowRadar(
            cells=[cloud_cell(cell["east_m"], cell["north_m"] - 1300.0)]
        )
        tmap.update(47.0, 11.0, 1200.0, terrain, weather, settings, 60.0, radar)
        after = next(c for c in tmap.candidates if c["key"] == key)
        self.assertNotEqual(before[0], after["lifecycle_seconds"])
        self.assertLess(after["placement_quality"], before[1])


class TestCandidateFading(unittest.TestCase):
    """A candidate near the glider fades out; it never pops in one tick."""

    def setUp(self):
        self.tmap = ThermalMap()
        self.tmap._reference_latitude_degrees = 47.0
        self.tmap._reference_longitude_degrees = 11.0
        self.settings = Settings()
        self.settings.cloud_thermal_coverage = 1.0
        self.weather = make_weather(wind_speed_mps=0.0)

    def _cloud_tmap(self):
        radar = StubRadar(cells=[cloud_cell(0.0, 0.0, ratio=0.9)])
        self.tmap.update(
            47.0, 11.0, 1200.0, StubTerrain(), self.weather, self.settings,
            0.25, radar,
        )
        self.assertTrue(self.tmap.candidates)
        return radar

    def _terrain_tmap(self):
        self.settings.cloud_thermals_enabled = False
        for _ in range(120):
            self.tmap.update(
                47.0, 11.0, 1200.0, StubTerrain(), self.weather,
                self.settings, 0.25, None,
            )
            if self.tmap.scan_generation_complete and self.tmap.candidates:
                break
        self.assertTrue(self.tmap.candidates)
        # Let the new candidates finish fading in, so fade-out tests
        # start from full strength.
        self.tmap._advance_candidate_fades(THERMAL_CANDIDATE_FADE_SECONDS)
        return self.tmap.candidates[0]

    def test_fade_factor_tapers_intensity_and_expires(self):
        candidate = {
            "thermal_height_agl_m": 400.0,
            "max_height_agl_m": 2000.0,
            "lifecycle_factor": 1.0,
            "in_cloud_lift_factor": 1.0,
            "environment_factor": 1.0,
            "placement_quality": 1.0,
            "fade_factor": 0.5,
        }
        self.assertAlmostEqual(thermal_intensity(candidate), 0.5)

        self.tmap.candidates = [candidate]
        self.tmap._begin_candidate_fade(candidate)
        self.tmap._advance_candidate_fades(THERMAL_CANDIDATE_FADE_SECONDS)
        self.assertEqual(self.tmap.candidates, [])

    def test_new_cloud_candidates_fade_in(self):
        radar = self._cloud_tmap()
        factors = [c["fade_factor"] for c in self.tmap.candidates]
        self.assertTrue(self.tmap.candidates)
        self.assertTrue(all(0.0 < factor < 0.1 for factor in factors))

        nearest = min(
            self.tmap.candidates, key=lambda c: c["base_distance_m"]
        )
        self.assertAlmostEqual(
            thermal_intensity(nearest)
            / thermal_intensity({**nearest, "fade_factor": 1.0}),
            nearest["fade_factor"],
        )

        for _ in range(60):
            self.tmap.update(
                47.0, 11.0, 1200.0, StubTerrain(), self.weather,
                self.settings, 0.25, radar,
            )

        self.assertTrue(
            all(c["fade_factor"] == 1.0 for c in self.tmap.candidates)
        )

    def test_reselection_carries_the_fade_level(self):
        radar = self._cloud_tmap()
        self.tmap._advance_candidate_fades(
            THERMAL_CANDIDATE_FADE_SECONDS / 2.0
        )
        key = self.tmap.candidates[0]["key"]
        level = self.tmap.candidates[0]["fade_factor"]
        self.assertGreater(level, 0.4)
        self.assertLess(level, 0.6)

        # A forced re-derive rebuilds the dicts; the fade level must
        # carry over instead of restarting at 0 or popping back to 1.
        self.tmap._cloud_origin = (99999.0, 99999.0)
        self.tmap._select_cloud_candidates(
            0.0, 0.0, 1200.0, self.weather, self.settings, radar
        )
        kept = next(c for c in self.tmap.candidates if c["key"] == key)
        self.assertAlmostEqual(kept["fade_factor"], level)
        self.assertFalse(kept["fading"])

        # A fading candidate that gets reselected resumes fading in
        # from its current level rather than popping to full.
        kept["fading"] = True
        kept["fade_factor"] = 0.4
        self.tmap._cloud_origin = (99999.0, 99999.0)
        self.tmap._select_cloud_candidates(
            0.0, 0.0, 1200.0, self.weather, self.settings, radar
        )
        revived = next(c for c in self.tmap.candidates if c["key"] == key)
        self.assertAlmostEqual(revived["fade_factor"], 0.4)
        self.assertFalse(revived["fading"])

    def test_cloud_candidates_fade_when_rederive_drops_them(self):
        self._cloud_tmap()
        # Mature the fade-in first so the fade-out starts at full strength.
        self.tmap._advance_candidate_fades(THERMAL_CANDIDATE_FADE_SECONDS)
        nearest = min(
            self.tmap.candidates, key=lambda c: c["base_distance_m"]
        )
        key = nearest["key"]

        # The cloud vanishes from the radar and the glider moves far
        # enough to force a re-derive in a single tick.
        empty_radar = StubRadar(cells=[])
        empty_radar.available = True
        far_latitude = 47.0 + 1500.0 / 111320.0
        self.tmap.update(
            far_latitude, 11.0, 1200.0, StubTerrain(), self.weather,
            self.settings, 0.25, empty_radar,
        )

        kept = next(c for c in self.tmap.candidates if c["key"] == key)
        self.assertTrue(kept["fading"])
        self.assertLess(kept["fade_factor"], 1.0)
        self.assertGreater(kept["fade_factor"], 0.9)
        self.assertAlmostEqual(
            thermal_intensity(kept)
            / thermal_intensity({**kept, "fade_factor": 1.0}),
            kept["fade_factor"],
        )

        for _ in range(60):
            self.tmap.update(
                far_latitude, 11.0, 1200.0, StubTerrain(), self.weather,
                self.settings, 0.25, empty_radar,
            )

        self.assertNotIn(key, [c["key"] for c in self.tmap.candidates])

    def test_terrain_candidate_fades_when_rained_on(self):
        candidate = self._terrain_tmap()
        key = candidate["key"]
        rain_cell = cloud_cell(
            candidate["base_east_m"], candidate["base_north_m"], ratio=0.9
        )
        rain_cell["precipitation_ratio"] = 0.9
        radar = StubRadar(cells=[rain_cell])

        self.tmap.update(
            47.0, 11.0, 1200.0, StubTerrain(), self.weather, self.settings,
            0.25, radar,
        )

        kept = next(c for c in self.tmap.candidates if c["key"] == key)
        self.assertTrue(kept["fading"])

        for _ in range(60):
            self.tmap.update(
                47.0, 11.0, 1200.0, StubTerrain(), self.weather,
                self.settings, 0.25, radar,
            )

        self.assertNotIn(key, [c["key"] for c in self.tmap.candidates])

    def test_source_switch_fades_the_old_regimes_candidates(self):
        radar = self._cloud_tmap()
        self.settings.cloud_thermals_enabled = False

        for _ in range(80):
            self.tmap.update(
                47.0, 11.0, 1200.0, StubTerrain(), self.weather,
                self.settings, 0.25, radar,
            )
            if self.tmap.source == "terrain":
                break

        self.assertEqual(self.tmap.source, "terrain")
        cloud_candidates = [
            c for c in self.tmap.candidates if c.get("cloud_sourced")
        ]
        self.assertTrue(cloud_candidates)
        self.assertTrue(all(c["fading"] for c in cloud_candidates))

    def test_candidate_past_retention_fades_then_expires(self):
        candidate = self._terrain_tmap()
        key = candidate["key"]
        far_latitude = 47.0 + 6000.0 / 111320.0

        self.tmap.update(
            far_latitude, 11.0, 1200.0, StubTerrain(), self.weather,
            self.settings, 0.25, None,
        )
        self.assertIn(key, [c["key"] for c in self.tmap.candidates])

        for _ in range(60):
            self.tmap.update(
                far_latitude, 11.0, 1200.0, StubTerrain(), self.weather,
                self.settings, 0.25, None,
            )

        self.assertNotIn(key, [c["key"] for c in self.tmap.candidates])
class TestEnvironmentGateFading(unittest.TestCase):
    """A weather verdict reaches candidates over seconds, never a tick."""

    def setUp(self):
        self.tmap = ThermalMap()
        self.settings = Settings()
        self.settings.cloud_thermal_coverage = 1.0
        self.weather = make_weather(wind_speed_mps=0.0)
        self.radar = StubRadar(cells=[cloud_cell(0.0, 0.0, ratio=0.9)])
        self.tmap.update(
            47.0, 11.0, 1200.0, StubTerrain(), self.weather,
            self.settings, 0.25, self.radar,
        )
        self.assertTrue(self.tmap.candidates)
        self.tmap._advance_candidate_fades(THERMAL_CANDIDATE_FADE_SECONDS)
        self.factor = self.tmap.candidates[0]["environment_factor"]
        self.assertGreater(self.factor, 0.9)
        self.bad_weather = make_weather(
            wind_speed_mps=0.0, precipitation_on_aircraft_ratio=0.9
        )

    def _update(self, weather, ticks):
        for _ in range(ticks):
            self.tmap.update(
                47.0, 11.0, 1200.0, StubTerrain(), weather,
                self.settings, 0.25, self.radar,
            )

    def test_brief_rejection_never_fades_thermals(self):
        # One bad 1 s weather sample (4 ticks) is inside the confirm
        # window: status and factor are both untouched.
        self._update(self.bad_weather, 4)

        for candidate in self.tmap.candidates:
            self.assertEqual(candidate["status"], "Eligible")
            self.assertAlmostEqual(
                candidate["environment_factor"], self.factor
            )

    def test_sustained_rejection_fades_then_reports_rejected(self):
        step = 0.25 / THERMAL_ENVIRONMENT_FADE_SECONDS
        factors = []
        statuses = []

        for _ in range(120):
            self._update(self.bad_weather, 1)
            candidate = self.tmap.candidates[0]
            factors.append(candidate["environment_factor"])
            statuses.append(candidate["status"])

        # Held through the confirm window, then eased to zero in steps
        # no larger than one tick's share of the fade.
        self.assertAlmostEqual(factors[0], self.factor)
        self.assertTrue(any(0.0 < factor < self.factor for factor in factors))
        for earlier, later in zip(factors, factors[1:]):
            self.assertLessEqual(earlier - later, step + 1e-9)
            self.assertGreaterEqual(earlier - later, -1e-9)

        # Still "Eligible" while the factor fades; "Rejected" only
        # once it has reached zero.
        for factor, status in zip(factors, statuses):
            if factor > 0.0:
                self.assertEqual(status, "Eligible")

        self.assertEqual(factors[-1], 0.0)
        self.assertEqual(statuses[-1], "Rejected: precipitation")

    def test_reopening_eases_the_factor_back(self):
        confirm_ticks = int(
            THERMAL_ENVIRONMENT_CONFIRM_SECONDS / 0.25
        ) + 2
        fade_ticks = int(THERMAL_ENVIRONMENT_FADE_SECONDS / 0.25) + 2
        self._update(self.bad_weather, confirm_ticks + fade_ticks)
        self.assertEqual(
            self.tmap.candidates[0]["status"], "Rejected: precipitation"
        )

        self._update(self.weather, 1)
        candidate = self.tmap.candidates[0]
        self.assertEqual(candidate["status"], "Eligible")
        # Back, but only by one tick's share of the fade.
        self.assertLess(candidate["environment_factor"], self.factor)
        self.assertLessEqual(
            candidate["environment_factor"],
            0.25 / THERMAL_ENVIRONMENT_FADE_SECONDS + 1e-9,
        )

        self._update(self.weather, fade_ticks + 4)
        self.assertAlmostEqual(
            self.tmap.candidates[0]["environment_factor"],
            self.factor,
            places=6,
        )

    def test_placement_quality_eases_toward_its_target(self):
        self.settings.cloud_thermals_enabled = False
        tmap = ThermalMap()
        weather = make_weather(wind_speed_mps=0.0)

        for _ in range(120):
            tmap.update(
                47.0, 11.0, 1200.0, StubTerrain(), weather,
                self.settings, 0.25, None,
            )
            if tmap.scan_generation_complete and tmap.candidates:
                break

        candidate = tmap.candidates[0]
        before = candidate["placement_quality"]
        target = before * 0.2
        candidate["placement_quality_target"] = target

        tmap._update_drifted_positions(
            0.0, 0.0, 1200.0, weather, self.settings, 0.25
        )
        moved = candidate["placement_quality"]
        self.assertLess(moved, before)
        self.assertGreater(moved, target)
        self.assertAlmostEqual(
            before - moved,
            0.25 / THERMAL_PLACEMENT_TRANSITION_SECONDS,
            places=9,
        )

        tmap._update_drifted_positions(
            0.0, 0.0, 1200.0, weather, self.settings, 60.0
        )
        self.assertAlmostEqual(candidate["placement_quality"], target)

    def test_geometry_eases_toward_remeasured_radii_and_top(self):
        # A re-derive measures a smaller core and a lower top: the
        # applied values must glide there, not step (a stepped radius
        # flips lift to sink, a stepped top switches lift off).
        candidate = self.tmap.candidates[0]
        radius_before = candidate["base_core_radius_m"]
        top_before = candidate["max_height_agl_m"]
        candidate["base_core_radius_target_m"] = radius_before * 0.5
        candidate["max_height_target_agl_m"] = top_before * 0.5

        self.tmap._update_drifted_positions(
            0.0, 0.0, 1200.0, self.weather, self.settings, 0.25
        )

        self.assertLess(candidate["base_core_radius_m"], radius_before)
        self.assertGreater(
            candidate["base_core_radius_m"], radius_before * 0.5
        )
        self.assertLess(candidate["max_height_agl_m"], top_before)
        self.assertGreater(
            candidate["max_height_agl_m"], top_before * 0.5
        )

        self.tmap._update_drifted_positions(
            0.0, 0.0, 1200.0, self.weather, self.settings, 60.0
        )
        self.assertAlmostEqual(
            candidate["base_core_radius_m"], radius_before * 0.5, delta=2.0
        )
        self.assertAlmostEqual(
            candidate["max_height_agl_m"], top_before * 0.5, delta=2.0
        )

