import math
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from updraft.constants import (
    WAVE_ALTITUDE_FULL_STRENGTH_AGL_M,
    WAVE_ALTITUDE_TOP_M,
    WAVE_WIND_MAX_DIRECTION_SPREAD_DEGREES,
    WAVE_WIND_MAX_SPEED_RANGE_MPS,
    WAVE_WIND_MIN_HISTORY_SECONDS,
)
from updraft.wave_map import WaveMap


def make_wave_weather(**overrides):
    history = [
        {"age_seconds": 0.0, "wind_direction_degrees": 270.0, "wind_speed_mps": 15.0},
        {
            "age_seconds": WAVE_WIND_MIN_HISTORY_SECONDS + 2.0,
            "wind_direction_degrees": 272.0,
            "wind_speed_mps": 15.5,
        },
    ]
    weather = types.SimpleNamespace(
        available=True,
        precipitation_rate_alt=0.0,
        precipitation_on_aircraft_ratio=0.0,
        cloud_layers=[],
        thermal_climb_mps=0.0,
        wind_speed_mps=15.0,
        wind_direction_degrees=270.0,
        vertical_wind_samples=[
            {
                "label": "Ridge proxy",
                "altitude_msl_m": 1500.0,
                "wind_direction_degrees": 270.0,
                "wind_speed_mps": 15.0,
            }
        ],
        wave_wind_history=history,
    )
    for k, v in overrides.items():
        setattr(weather, k, v)
    return weather


class RidgeTerrain:
    """North-south ridge west of reference longitude, sloping down to the east."""

    def __init__(self, ref_lat=47.0, ref_lon=11.0, plateau_start_east_m=None):
        self.available = True
        self.ref_lat = ref_lat
        self.ref_lon = ref_lon
        self.plateau_start_east_m = plateau_start_east_m

    def sample_location(self, lat, lon, _alt):
        east_m = (
            math.radians(lon - self.ref_lon)
            * 6371000.0
            * math.cos(math.radians(self.ref_lat))
        )
        # Main crest around east_m = -2500 m, elevation 2000 m, dropping to 500 m leeward
        ridge = 500.0 + 1500.0 * math.exp(-((east_m + 2500.0) / 1000.0) ** 2)
        if self.plateau_start_east_m is not None and east_m >= self.plateau_start_east_m:
            ridge = max(ridge, 2600.0)
        return {
            "elevation_msl_m": ridge,
            "normal_x": 0.0,
            "normal_y": 1.0,
            "normal_z": 0.0,
            "is_wet": False,
        }


class TestWaveMap(unittest.TestCase):
    def test_altitude_factor_envelope(self):
        wmap = WaveMap()
        self.assertAlmostEqual(wmap._altitude_factor(1000.0, 0.0), 0.20)
        self.assertGreater(
            wmap._altitude_factor(1500.0, 500.0),
            0.50,
        )
        self.assertEqual(
            wmap._altitude_factor(2000.0, WAVE_ALTITUDE_FULL_STRENGTH_AGL_M),
            1.0,
        )
        self.assertEqual(wmap._altitude_factor(WAVE_ALTITUDE_TOP_M, 5000.0), 0.0)

    def test_direction_spread_handles_north_wraparound(self):
        wmap = WaveMap()
        self.assertAlmostEqual(wmap._direction_spread_degrees([350.0, 10.0]), 20.0)
        self.assertAlmostEqual(wmap._direction_spread_degrees([90.0]), 0.0)

    def test_environment_gating_rules(self):
        wmap = WaveMap()

        wmap._assess_environment(make_wave_weather())
        self.assertTrue(wmap.environment_eligible)

        wmap._assess_environment(make_wave_weather(precipitation_on_aircraft_ratio=0.1))
        self.assertFalse(wmap.environment_eligible)

        wmap._assess_environment(
            make_wave_weather(
                cloud_layers=[{"type": "Cumulonimbus", "coverage_percent": 10.0}]
            )
        )
        self.assertFalse(wmap.environment_eligible)

        wmap._assess_environment(
            make_wave_weather(
                wave_wind_history=[
                    {"age_seconds": 0.0, "wind_direction_degrees": 270.0, "wind_speed_mps": 10.0},
                    {
                        "age_seconds": 25.0,
                        "wind_direction_degrees": 270.0,
                        "wind_speed_mps": 10.0 + WAVE_WIND_MAX_SPEED_RANGE_MPS + 1.0,
                    },
                ]
            )
        )
        self.assertFalse(wmap.environment_eligible)

        wmap._assess_environment(
            make_wave_weather(
                wave_wind_history=[
                    {"age_seconds": 0.0, "wind_direction_degrees": 200.0, "wind_speed_mps": 15.0},
                    {
                        "age_seconds": 25.0,
                        "wind_direction_degrees": 200.0 + WAVE_WIND_MAX_DIRECTION_SPREAD_DEGREES + 5.0,
                        "wind_speed_mps": 15.0,
                    },
                ]
            )
        )
        self.assertFalse(wmap.environment_eligible)

    def _run_wave_flight(self, wmap, terrain, weather):
        # Complete the initial regional scan, then fly north along the ridge
        # with enough ticks per 500 m grid step for each scan pass to finish.
        lat = 47.0
        for _ in range(290):
            wmap.update(lat, 11.0, 2500.0, 1500.0, terrain, weather, elapsed_seconds=2.0)

        for step in range(100):
            if step % 10 == 0:
                lat += 500.0 / 111320.0
            wmap.update(lat, 11.0, 2500.0, 1500.0, terrain, weather, elapsed_seconds=2.0)

    def test_ridge_detection_promotes_source_and_builds_lee_bands(self):
        wmap = WaveMap()
        weather = make_wave_weather()
        terrain = RidgeTerrain()

        self._run_wave_flight(wmap, terrain, weather)

        self.assertTrue(wmap.regional_scan_complete)
        self.assertTrue(wmap.regional_sources)
        active = [s for s in wmap.regional_sources if s["state"] == "active"]
        self.assertTrue(active)
        self.assertTrue(active[0]["wind_eligible"])
        self.assertTrue(wmap.wave_bands)
        self.assertEqual(wmap.wave_bands[0]["kind"], "Lift")
        self.assertEqual(wmap.wave_bands[1]["kind"], "Sink")
        self.assertIsNotNone(wmap.rotor_zone)
        d1, d2 = wmap.lenticular_distances()
        self.assertGreater(d2, d1)

    def test_downwind_higher_terrain_blocks_wave_bands(self):
        wmap = WaveMap()
        weather = make_wave_weather()
        terrain = RidgeTerrain(plateau_start_east_m=0.0)

        self._run_wave_flight(wmap, terrain, weather)

        self.assertEqual(wmap.wave_bands, [])
        self.assertGreater(wmap.blocked_source_count, 0)


if __name__ == "__main__":
    unittest.main()
