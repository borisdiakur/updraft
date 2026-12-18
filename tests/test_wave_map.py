import math
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from updraft.constants import (
    RIDGE_TOP_PROXY_AGL_M,
    WAVE_ALTITUDE_GROUND_FLOOR,
    WAVE_ALTITUDE_MINIMUM_AGL_M,
    WAVE_ALTITUDE_FULL_STRENGTH_AGL_M,
    WAVE_ALTITUDE_TOP_M,
    WAVE_BAND_SPACING_MAX_M,
    WAVE_MIN_CROSSWIND_MPS,
    WAVE_REGIONAL_PROBE_MAX_ATTEMPTS,
    WAVE_SHAPE_MAX_STATIONS,
    WAVE_STRONG_CROSSWIND_MPS,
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


def wind_history(speeds, directions):
    return [
        {
            "age_seconds": float(index),
            "wind_speed_mps": speed,
            "wind_direction_degrees": direction,
        }
        for index, (speed, direction) in enumerate(
            zip(speeds, directions)
        )
    ]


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


class ConeTerrain:
    """A lone volcano on a flat plain, 2500 m high with 0.25 slopes."""

    def __init__(self, ref_lat=47.0, ref_lon=11.0):
        self.available = True
        self.ref_lat = ref_lat
        self.ref_lon = ref_lon

    def sample_location(self, lat, lon, _alt):
        north = (lat - self.ref_lat) * 111320.0
        east = (lon - self.ref_lon) * 111320.0 * math.cos(
            math.radians(self.ref_lat)
        )
        radius = math.hypot(east, north)

        return {
            "elevation_msl_m": 200.0 + max(0.0, 2300.0 - 0.25 * radius),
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

    def test_altitude_factor_is_monotonic_near_the_ground(self):
        # Regression: the low branch once reached ~1.0 at 149 m and the
        # smoothstep branch restarted at 0 at 150 m.
        wmap = WaveMap()
        factors = [
            wmap._altitude_factor(2000.0, agl_m)
            for agl_m in (0.0, 75.0, 149.0, 150.0, 151.0, 300.0, 500.0, 750.0)
        ]

        self.assertEqual(factors, sorted(factors))
        self.assertAlmostEqual(
            wmap._altitude_factor(2000.0, WAVE_ALTITUDE_MINIMUM_AGL_M),
            WAVE_ALTITUDE_GROUND_FLOOR,
        )
        self.assertAlmostEqual(
            wmap._altitude_factor(2000.0, WAVE_ALTITUDE_MINIMUM_AGL_M - 1.0),
            WAVE_ALTITUDE_GROUND_FLOOR,
        )

    def test_wind_strength_factor_ramps_from_zero_at_minimum(self):
        wmap = WaveMap()

        self.assertEqual(wmap._wind_strength_factor(0.0), 0.0)
        self.assertEqual(
            wmap._wind_strength_factor(WAVE_MIN_CROSSWIND_MPS), 0.0
        )
        self.assertEqual(
            wmap._wind_strength_factor(WAVE_STRONG_CROSSWIND_MPS), 1.0
        )
        self.assertEqual(wmap._wind_strength_factor(100.0), 1.0)
        self.assertAlmostEqual(
            wmap._wind_strength_factor(
                0.5 * (WAVE_MIN_CROSSWIND_MPS + WAVE_STRONG_CROSSWIND_MPS)
            ),
            0.5,
        )

    def _eligible_source(self, wmap, bearing_degrees):
        source = {"bearing_degrees": bearing_degrees, "terrain_strength": 1.0}
        wmap._set_source_eligibility(source)
        return source

    def test_source_strength_uses_the_across_ridge_wind(self):
        wmap = WaveMap()
        wmap.environment_eligible = True
        wmap.environment_message = "steady"
        wmap.wind_to_bearing_degrees = 90.0
        wmap.wind_speed_mps = 15.0

        square = self._eligible_source(wmap, 0.0)
        self.assertTrue(square["wind_eligible"])
        self.assertAlmostEqual(
            square["strength"],
            wmap._wind_strength_factor(15.0),
        )

        # 60 degrees of crosswind axis difference: same total wind, but
        # the across-ridge component (and so the strength) is less.
        oblique = self._eligible_source(wmap, 30.0)
        self.assertTrue(oblique["wind_eligible"])
        self.assertLess(oblique["strength"], square["strength"])

        # Fast enough overall, too weak across this ridge: ineligible.
        wmap.wind_speed_mps = 8.0
        weak = self._eligible_source(wmap, 30.0)
        self.assertFalse(weak["wind_eligible"])
        self.assertIn("cross-ridge wind", weak["eligibility_message"])

    def test_source_eligibility_hysteresis_holds_until_drop_thresholds(self):
        # Establishing eligibility needs the full thresholds; an
        # already-eligible source keeps it through the hysteresis band
        # (wind oscillating around the establishing values must not
        # flap eligibility, and with it render strength, each sample).
        wmap = WaveMap()
        wmap.environment_eligible = True
        wmap.environment_message = "steady"
        wmap.wind_to_bearing_degrees = 90.0
        wmap.wind_speed_mps = 15.0

        source = self._eligible_source(wmap, 0.0)
        self.assertTrue(source["wind_eligible"])

        # Below the establishing minimum (7.7) but above the drop
        # threshold (6.2): still eligible, with a small strength.
        wmap.wind_speed_mps = 7.0
        wmap._set_source_eligibility(source)
        self.assertTrue(source["wind_eligible"])
        self.assertGreater(source["strength"], 0.0)

        # A fresh source at the same wind is not eligible.
        fresh = self._eligible_source(wmap, 0.0)
        self.assertFalse(fresh["wind_eligible"])

        # Below the drop threshold eligibility is lost.
        wmap.wind_speed_mps = 6.0
        wmap._set_source_eligibility(source)
        self.assertFalse(source["wind_eligible"])

        # Angle hysteresis likewise: re-establish square-on, then
        # veer through the band between the drop (52 deg) and
        # establishing (60 deg) angles.
        wmap.wind_speed_mps = 15.0
        source["bearing_degrees"] = 0.0
        wmap._set_source_eligibility(source)
        self.assertTrue(source["wind_eligible"])

        source["bearing_degrees"] = 35.0  # 55 deg off the wind
        wmap._set_source_eligibility(source)
        self.assertTrue(source["wind_eligible"])

        source["bearing_degrees"] = 45.0  # 45 deg off the wind
        wmap._set_source_eligibility(source)
        self.assertFalse(source["wind_eligible"])

        fresh = self._eligible_source(wmap, 35.0)
        self.assertFalse(fresh["wind_eligible"])

    def test_band_spacing_eases_toward_a_new_wind(self):
        wmap = self._map_with_wind()
        wmap.wind_to_bearing_degrees = 90.0
        wmap.wind_speed_mps = 15.0

        wmap._build_geometry(0.25)
        initial = wmap.band_spacing_m
        self.assertAlmostEqual(initial, wmap._band_spacing())

        wmap.wind_speed_mps = WAVE_STRONG_CROSSWIND_MPS
        wmap._build_geometry(0.25)

        # One tick moves the far bands only part of the way.
        self.assertGreater(wmap.band_spacing_m, initial)
        self.assertLess(wmap.band_spacing_m, WAVE_BAND_SPACING_MAX_M)

        for _ in range(400):
            wmap._build_geometry(0.25)

        self.assertAlmostEqual(
            wmap.band_spacing_m, WAVE_BAND_SPACING_MAX_M, delta=1.0
        )

    def test_elevation_gap_fill_interpolates_the_interior_only(self):
        filled = WaveMap._fill_elevation_gaps(
            {
                (0, 0): 0.0,
                (2, 0): 100.0,
                (0, 2): 0.0,
                (2, 2): 100.0,
            }
        )

        self.assertEqual(filled[(1, 0)], 50.0)
        self.assertEqual(filled[(1, 1)], 50.0)
        self.assertNotIn((3, 0), filled)
        self.assertNotIn((-1, 0), filled)

    def test_elevation_smoothing_keeps_a_linear_slope(self):
        smoothed = WaveMap._smoothed_elevations(
            {(x_index, 0): x_index * 100.0 for x_index in range(5)}
        )

        self.assertEqual(smoothed[(2, 0)], 200.0)

    def test_candidates_bridge_an_interior_missing_lee_cell(self):
        wmap = self._map_with_wind()
        wmap.regional_bounds = (0, 0, 0, 0)
        wmap.wind_to_bearing_degrees = 90.0
        wmap.wind_speed_mps = 15.0
        cells = {}

        for y_index in range(6):
            for x_index, elevation in (
                (-1, 900.0),
                (0, 1000.0),
                (2, 400.0),
                (3, 400.0),
            ):
                cells[(x_index, y_index)] = {
                    "sample": {
                        "elevation_msl_m": elevation,
                        "is_wet": False,
                    }
                }
            cells[(1, y_index)] = {"sample": None}

        candidates = wmap._candidates(cells)

        self.assertEqual(len(candidates), 1)
        self.assertGreater(candidates[0]["mean_drop_m"], 0.0)

    def test_direction_spread_handles_north_wraparound(self):
        wmap = WaveMap()
        self.assertAlmostEqual(wmap._direction_spread_degrees([350.0, 10.0]), 20.0)
        self.assertAlmostEqual(wmap._direction_spread_degrees([90.0]), 0.0)

    def _assess_sustained(self, wmap, weather, seconds=10.0):
        # One call sets the close reason, later calls accumulate the
        # confirmation time, so assess for longer than the confirm window.
        steps = int(seconds) + 2
        for _ in range(steps):
            wmap._assess_environment(weather, elapsed_seconds=1.0)

    def test_environment_gating_rules(self):
        wmap = WaveMap()

        wmap._assess_environment(make_wave_weather())
        self.assertTrue(wmap.environment_eligible)

        # Precipitation on the airframe is a visual effect; it used to
        # close the gate (and read as "rain") whenever it was nonzero.
        wmap._assess_environment(
            make_wave_weather(precipitation_on_aircraft_ratio=0.1)
        )
        self.assertTrue(wmap.environment_eligible)

        wmap = WaveMap()
        wmap._assess_environment(make_wave_weather())
        self.assertTrue(wmap.environment_eligible)
        self._assess_sustained(
            wmap,
            make_wave_weather(
                cloud_layers=[{"type": "Cumulonimbus", "coverage_percent": 10.0}]
            ),
        )
        self.assertFalse(wmap.environment_eligible)

        self._assess_sustained(
            wmap,
            make_wave_weather(
                wave_wind_history=[
                    {"age_seconds": 0.0, "wind_direction_degrees": 270.0, "wind_speed_mps": 10.0},
                    {
                        "age_seconds": 25.0,
                        "wind_direction_degrees": 270.0,
                        "wind_speed_mps": 10.0 + WAVE_WIND_MAX_SPEED_RANGE_MPS + 1.0,
                    },
                ]
            ),
        )
        self.assertFalse(wmap.environment_eligible)

        self._assess_sustained(
            wmap,
            make_wave_weather(
                wave_wind_history=[
                    {"age_seconds": 0.0, "wind_direction_degrees": 200.0, "wind_speed_mps": 15.0},
                    {
                        "age_seconds": 25.0,
                        "wind_direction_degrees": 200.0 + WAVE_WIND_MAX_DIRECTION_SPREAD_DEGREES + 5.0,
                        "wind_speed_mps": 15.0,
                    },
                ]
            ),
        )
        self.assertFalse(wmap.environment_eligible)

    def test_gate_close_confirms_by_reason_not_message_values(self):
        # Precipitation never closes the wave gate at any rate: lee
        # waves coexist with rain and snow.
        wmap = WaveMap()
        wmap._assess_environment(make_wave_weather())
        self.assertTrue(wmap.environment_eligible)

        self._assess_sustained(
            wmap, make_wave_weather(precipitation_rate_alt=0.90)
        )
        self.assertTrue(wmap.environment_eligible)

        # Confirmation is keyed on the reason category: the convective
        # climb value in the message changes every sample, and keying
        # on the full text would reset the timer forever.
        for climb in (2.6, 2.8, 3.0, 3.2, 3.4, 3.6, 3.8, 4.0):
            wmap._assess_environment(
                make_wave_weather(thermal_climb_mps=climb),
                elapsed_seconds=1.0,
            )

        self.assertFalse(wmap.environment_eligible)
        self.assertIn("convective climb", wmap.environment_message)

    def test_collecting_history_is_held_through_the_refill(self):
        # A restarted wind window (weather step, new ridge reference)
        # must not flash the gate closed for the whole refill.
        wmap = WaveMap()
        wmap._assess_environment(make_wave_weather())
        self.assertTrue(wmap.environment_eligible)

        for _ in range(10):
            wmap._assess_environment(
                make_wave_weather(wave_wind_history=[]),
                elapsed_seconds=1.0,
            )

        self.assertTrue(wmap.environment_eligible)

    def test_single_wind_outlier_does_not_close_the_gate(self):
        wmap = WaveMap()
        speeds = [15.0] * 30
        directions = [270.0] * 30
        speeds[15] = 15.0 + WAVE_WIND_MAX_SPEED_RANGE_MPS + 2.0
        directions[15] = 270.0 + WAVE_WIND_MAX_DIRECTION_SPREAD_DEGREES + 10.0

        wmap._assess_environment(
            make_wave_weather(
                wave_wind_history=wind_history(speeds, directions)
            )
        )

        self.assertTrue(wmap.environment_eligible)

    def test_sustained_speed_spread_still_closes_the_gate(self):
        wmap = WaveMap()
        speeds = [
            10.0 + 8.0 * (index / 29.0) for index in range(30)
        ]

        wmap._assess_environment(
            make_wave_weather(
                wave_wind_history=wind_history(
                    speeds,
                    [270.0] * 30,
                )
            )
        )

        self.assertFalse(wmap.environment_eligible)
        self.assertIn("wind speed spread", wmap.environment_message)

    def test_sustained_direction_spread_still_closes_the_gate(self):
        wmap = WaveMap()
        directions = [
            200.0 + 40.0 * (index / 29.0) for index in range(30)
        ]

        wmap._assess_environment(
            make_wave_weather(
                wave_wind_history=wind_history(
                    [15.0] * 30,
                    directions,
                )
            )
        )

        self.assertFalse(wmap.environment_eligible)
        self.assertIn("wind direction spread", wmap.environment_message)

    def test_wave_reference_follows_the_detected_ridge(self):
        wmap = WaveMap()
        weather = make_wave_weather()

        self._run_wave_flight(wmap, RidgeTerrain(), weather)

        reference = weather.wave_reference
        self.assertIsNotNone(reference)
        source = next(
            source
            for source in wmap.regional_sources
            if source["source_id"] == reference["source_id"]
        )
        self.assertEqual(
            reference["latitude"],
            source["target_latitude"],
        )
        self.assertEqual(
            reference["longitude"],
            source["target_longitude"],
        )
        self.assertAlmostEqual(
            reference["altitude_msl_m"],
            source["crest_elevation_msl_m"]
            + RIDGE_TOP_PROXY_AGL_M,
        )

    def test_wave_reference_wind_wins_over_the_ridge_proxy(self):
        wmap = WaveMap()
        weather = make_wave_weather(
            vertical_wind_samples=[
                {
                    "label": "Ridge proxy",
                    "altitude_msl_m": 1500.0,
                    "wind_direction_degrees": 250.0,
                    "wind_speed_mps": 8.0,
                },
                {
                    "label": "Wave reference",
                    "altitude_msl_m": 3000.0,
                    "wind_direction_degrees": 280.0,
                    "wind_speed_mps": 18.0,
                    "reference_source_id": 1,
                },
            ]
        )

        wmap._set_wind(weather)

        self.assertEqual(wmap.wind_sample_label, "Wave reference")
        self.assertAlmostEqual(wmap.wind_speed_mps, 18.0)
        self.assertAlmostEqual(wmap.wind_to_bearing_degrees, 100.0)

    def test_missing_reference_sample_holds_last_reference_wind(self):
        wmap = WaveMap()
        wmap.wave_reference = {
            "source_id": 1,
            "latitude": 47.0,
            "longitude": 11.0,
            "altitude_msl_m": 3000.0,
        }
        wmap._set_wind(
            make_wave_weather(
                vertical_wind_samples=[
                    {
                        "label": "Wave reference",
                        "altitude_msl_m": 3000.0,
                        "wind_direction_degrees": 280.0,
                        "wind_speed_mps": 18.0,
                    }
                ]
            )
        )
        self.assertAlmostEqual(wmap.wind_speed_mps, 18.0)

        # The reference query misses a round; the ridge proxy disagrees.
        # Switching to it for one round would jump the wave geometry.
        wmap._set_wind(make_wave_weather())

        self.assertAlmostEqual(wmap.wind_speed_mps, 18.0)
        self.assertAlmostEqual(wmap.wind_to_bearing_degrees, 100.0)
        self.assertIn("held", wmap.wind_sample_label)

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
        self.assertTrue(wmap.rotor_zones)
        self.assertEqual(wmap.rotor_zones[0]["kind"], "Rotor")
        d1, d2 = wmap.lenticular_distances()
        self.assertGreater(d2, d1)

    def test_downwind_higher_terrain_blocks_wave_bands(self):
        wmap = WaveMap()
        weather = make_wave_weather()
        terrain = RidgeTerrain(plateau_start_east_m=0.0)

        self._run_wave_flight(wmap, terrain, weather)

        self.assertEqual(wmap.wave_bands, [])
        self.assertGreater(wmap.blocked_source_count, 0)


    def test_crest_shape_follows_bent_crest_and_drop_widths(self):
        wmap = WaveMap()
        # East-west axis: along is east, cross is minus north.
        norths = [0.0, 0.0, -600.0, -600.0, -600.0, -600.0, 0.0, 0.0, 0.0]
        drops = [20.0, 200.0, 200.0, 200.0, 300.0, 200.0, 200.0, 200.0, 20.0]
        crest = [
            (drop, 0.0, index * 2 - 4, 0, 1500.0)
            for index, drop in enumerate(drops)
        ]
        points = [
            (float(500 * (index - 4)), north)
            for index, north in enumerate(norths)
        ]

        shape = wmap._crest_shape(crest, points, 0.0, 0.0, 1.0, 0.0)

        self.assertIsNotNone(shape)
        alongs = [station[0] for station in shape]
        self.assertEqual(alongs, sorted(alongs))
        self.assertAlmostEqual(alongs[0], -2000.0)
        self.assertAlmostEqual(alongs[-1], 2000.0)
        # The plateau of the bend survives smoothing at the centre.
        self.assertAlmostEqual(shape[4][1], 600.0)
        self.assertAlmostEqual(shape[0][1], 0.0)
        # Strongest drop is full width, weaker ends are narrower.
        self.assertAlmostEqual(shape[4][2], 1.0)
        self.assertLess(shape[0][2], shape[4][2])
        self.assertGreaterEqual(shape[0][2], 0.65)

    def test_crest_shape_thins_long_crests_to_max_stations(self):
        wmap = WaveMap()
        crest = [(100.0, 0.0, index, 0, 1500.0) for index in range(41)]
        points = [(float(500 * (index - 20)), 0.0) for index in range(41)]

        shape = wmap._crest_shape(crest, points, 0.0, 0.0, 1.0, 0.0)

        self.assertEqual(len(shape), WAVE_SHAPE_MAX_STATIONS)
        self.assertAlmostEqual(shape[0][0], -10000.0)
        self.assertAlmostEqual(shape[-1][0], 10000.0)

    def test_band_shape_extends_tapers_and_clips_to_zone_ends(self):
        wmap = WaveMap()
        crest_shape = ((-1000.0, 100.0, 0.8), (0.0, 300.0, 1.0), (1000.0, 100.0, 0.8))

        shape = wmap._band_shape(crest_shape, 3000.0)

        self.assertEqual(shape[0][0], -3000.0)
        self.assertEqual(shape[-1][0], 3000.0)
        # Missing ends extend flat from the crest ends...
        self.assertEqual(shape[0][1], 100.0)
        self.assertEqual(shape[-1][1], 100.0)
        # ...and taper to the end width fraction there.
        self.assertAlmostEqual(shape[0][2], 0.8 * 0.25)
        self.assertAlmostEqual(shape[-1][2], 0.8 * 0.25)
        middle = [station for station in shape if station[0] == 0.0][0]
        self.assertEqual(middle[1], 300.0)
        self.assertAlmostEqual(middle[2], 1.0)

        clipped = wmap._band_shape(
            ((-5000.0, 0.0, 1.0), (5000.0, 0.0, 1.0)), 3000.0
        )
        self.assertEqual(clipped[0][0], -3000.0)
        self.assertEqual(clipped[-1][0], 3000.0)
        self.assertAlmostEqual(clipped[0][2], 0.25)

        self.assertIsNone(wmap._band_shape(None, 3000.0))
        self.assertIsNone(wmap._band_shape(((0.0, 0.0, 1.0),), 3000.0))

    def test_build_geometry_carries_crest_shape_to_bands_and_rotors(self):
        wmap = self._map_with_wind()
        wmap.wind_to_bearing_degrees = 90.0
        wmap.wind_speed_mps = 15.0
        crest_shape = (
            (-3000.0, 0.0, 1.0),
            (-1500.0, 600.0, 0.8),
            (0.0, 900.0, 1.0),
            (1500.0, 600.0, 0.8),
            (3000.0, 0.0, 1.0),
        )
        source = wmap._new_source(
            self._candidate(crest_shape=crest_shape)
        )
        source["state"] = "active"
        source["render_strength"] = 1.0
        wmap.regional_sources = [source]
        wmap.blocking_cells = []
        wmap.blocking_sorted = True

        wmap._build_geometry(2.0)

        self.assertTrue(wmap.wave_bands)
        shape = wmap.wave_bands[0]["shape"]
        self.assertIsNotNone(shape)
        by_along = {station[0]: station for station in shape}
        self.assertAlmostEqual(by_along[0.0][1], 900.0)
        self.assertAlmostEqual(by_along[-3000.0][2], 0.25)
        self.assertLess(by_along[-3000.0][2], by_along[0.0][2])
        for band in wmap.wave_bands:
            self.assertEqual(band["shape"], shape)

        self.assertTrue(wmap.rotor_zones)
        self.assertEqual(wmap.rotor_zones[0]["shape"], shape)

    def _candidate(
        self, east_m=0.0, north_m=0.0, crest_m=1500.0, crest_shape=None
    ):
        return {
            "latitude": 47.0,
            "longitude": 11.0,
            "east_m": east_m,
            "north_m": north_m,
            "bearing_degrees": 0.0,
            "span_m": 6000.0,
            "mean_drop_m": 200.0,
            "crest_elevation_msl_m": crest_m,
            "half_length_m": 3000.0,
            "crest_shape": crest_shape,
            "score": 1000.0,
            "terrain_strength": 0.5,
        }

    def _map_with_wind(self):
        wmap = WaveMap()
        wmap.reference_latitude = 47.0
        wmap.reference_longitude = 11.0
        return wmap

    def _blocked_map(self):
        wmap = self._map_with_wind()
        wmap.wind_to_bearing_degrees = 90.0
        wmap.wind_speed_mps = 15.0
        source = wmap._new_source(self._candidate())
        source["state"] = "active"
        source["render_strength"] = 1.0
        wmap.regional_sources = [source]
        # One high cell squarely in the first lift band's footprint.
        wmap.blocking_cells = [(3000.0, wmap._band_spacing(), 0.0)]
        wmap.blocking_sorted = True
        return wmap, source

    def test_first_band_blocking_must_persist_before_dropping_wave(self):
        # This source renders at full strength (established), so the
        # longer established confirm applies: at the plain 6 s window
        # the wave is still held unblocked, not dropped.
        wmap, _source = self._blocked_map()

        for _ in range(3):
            wmap._build_geometry(2.0)
            self.assertTrue(wmap.wave_bands)
            self.assertFalse(
                any(band.get("_ghost") for band in wmap.wave_bands)
            )

        for _ in range(28):
            wmap._build_geometry(2.0)

        # Confirmed blocking stops the emitted bands, but the ones
        # already drawn fade out as ghosts instead of vanishing in
        # the tick the confirm expires.
        self.assertTrue(wmap.wave_bands)
        self.assertTrue(
            all(band.get("_ghost") for band in wmap.wave_bands)
        )
        self.assertGreater(wmap.blocked_source_count, 0)

        for _ in range(16):
            wmap._build_geometry(2.0)

        self.assertEqual(wmap.wave_bands, [])

    def test_weak_source_first_band_blocking_confirms_at_plain_window(self):
        # A barely-rendering source gets only the plain confirm: at
        # 6 s its bands are already gone (ghosts only).
        wmap, source = self._blocked_map()
        source["render_strength"] = 0.1

        for _ in range(3):
            wmap._build_geometry(2.0)

        self.assertTrue(wmap.wave_bands)
        self.assertTrue(
            all(band.get("_ghost") for band in wmap.wave_bands)
        )

    def test_transient_blocking_never_drops_wave(self):
        wmap, source = self._blocked_map()

        wmap._build_geometry(2.0)
        wmap.blocking_cells = []
        wmap._build_geometry(2.0)

        self.assertTrue(wmap.wave_bands)
        self.assertEqual(source["blocked_seconds"], 0.0)

    def test_blocker_between_crest_and_first_band_blocks_wave(self):
        # Outside the first band's footprint (which starts 0.56 spacings
        # downwind), so a footprint-only check let the train sail over it.
        wmap, source = self._blocked_map()
        spacing = wmap._band_spacing()
        wmap.blocking_cells = [(3000.0, 0.3 * spacing, 0.0)]

        # Established source: the longer confirm holds the unblocked
        # geometry for 60 s of builds before suppression.
        for _ in range(31):
            wmap._build_geometry(2.0)

        # No band is emitted any more; what remains only fades out.
        self.assertTrue(
            all(band.get("_ghost") for band in wmap.wave_bands)
        )
        self.assertTrue(
            all(zone.get("_ghost") for zone in wmap.rotor_zones)
        )
        self.assertGreater(wmap.blocked_source_count, 0)

        for _ in range(16):
            wmap._build_geometry(2.0)

        self.assertEqual(wmap.wave_bands, [])
        self.assertEqual(wmap.rotor_zones, [])
        self.assertAlmostEqual(
            source["blocked_downwind_m"], 0.3 * spacing, places=3
        )

    def test_blocker_in_gap_between_bands_truncates_train(self):
        wmap, source = self._blocked_map()
        spacing = wmap._band_spacing()
        wmap.blocking_cells = [(3000.0, 1.5 * spacing, 0.0)]

        wmap._build_geometry(2.0)

        self.assertEqual(len(wmap.wave_bands), 1)
        self.assertAlmostEqual(
            wmap.wave_bands[0]["center_east_m"], spacing, places=3
        )
        self.assertEqual(wmap.rotor_zones, [])
        self.assertAlmostEqual(
            source["blocked_downwind_m"], 1.5 * spacing, places=3
        )

    def _first_band(self, wmap, spacing):
        return next(
            (
                band
                for band in wmap.wave_bands
                if band["kind"] == "Lift"
                and abs(band["center_east_m"] - spacing) < 0.01
            ),
            None,
        )

    def test_blocker_beyond_first_band_leaves_it_at_full_strength(self):
        # A blocker in the gap truncates the train beyond it (those
        # bands fade out as ghosts), but the valid band before it is
        # not faded for a far-downwind blocker: the pilot flying to
        # the first lift band must find it still there.
        wmap, _source = self._blocked_map()
        spacing = wmap._band_spacing()
        wmap.blocking_cells = [(3000.0, 1.5 * spacing, 0.0)]

        for _ in range(30):
            wmap._build_geometry(2.0)

        band = self._first_band(wmap, spacing)
        self.assertIsNotNone(band)
        self.assertAlmostEqual(band["strength"], 1.0)
        self.assertIsNone(
            self._band_at(wmap, wmap.wave_bands, "Lift", 3.0 * spacing)
        )

    def test_unblocking_fades_far_bands_back_in(self):
        wmap, _source = self._blocked_map()
        spacing = wmap._band_spacing()
        wmap.blocking_cells = [(3000.0, 1.5 * spacing, 0.0)]

        for _ in range(6):
            wmap._build_geometry(2.0)

        # The first band was never faded by the downstream blocker.
        self.assertAlmostEqual(
            self._first_band(wmap, spacing)["strength"], 1.0
        )
        self.assertIsNone(
            self._band_at(wmap, wmap.wave_bands, "Lift", 3.0 * spacing)
        )

        wmap.blocking_cells = []
        wmap._build_geometry(0.25)
        far = self._band_at(wmap, wmap.wave_bands, "Lift", 3.0 * spacing)
        self.assertIsNotNone(far)
        # Returning, but faded in rather than popped to full.
        self.assertLess(far["strength"], 0.2)

        for _ in range(100):
            wmap._build_geometry(0.25)

        self.assertAlmostEqual(
            self._band_at(wmap, wmap.wave_bands, "Lift", 3.0 * spacing)[
                "strength"
            ],
            0.72,
            delta=0.002,
        )

    def test_geometry_wind_bearing_eases_toward_sampled_wind(self):
        # Band centres are laid out along the smoothed geometry wind,
        # so a sampled direction jump cannot teleport the zones in
        # one tick (the spacing already eased this way).
        wmap = self._map_with_wind()
        wmap.wind_to_bearing_degrees = 90.0
        wmap.wind_speed_mps = 15.0
        source = wmap._new_source(self._candidate())
        source["state"] = "active"
        source["render_strength"] = 1.0
        wmap.regional_sources = [source]
        wmap.blocking_cells = []
        wmap.blocking_sorted = True

        wmap._build_geometry(0.25)
        spacing = wmap.band_spacing_m
        band = wmap.wave_bands[0]
        self.assertEqual(band["kind"], "Lift")
        self.assertAlmostEqual(band["center_east_m"], spacing, places=3)

        wmap.wind_to_bearing_degrees = 180.0
        wmap._build_geometry(0.25)
        band = wmap.wave_bands[0]
        # Still laid out essentially east (the old bearing), not
        # teleported south along the newly sampled wind.
        self.assertGreater(band["center_east_m"], 0.9 * spacing)
        self.assertLess(abs(band["center_north_m"]), 0.2 * spacing)

        for _ in range(400):
            wmap._build_geometry(0.25)

        band = wmap.wave_bands[0]
        self.assertLess(band["center_north_m"], -0.9 * spacing)

    def test_band_strength_glides_to_new_target(self):
        # A target strength that steps in one tick (a reinforcement
        # contribution toggling, a source strength change) must not
        # step the emitted band strength with it.
        wmap, source = self._blocked_map()
        spacing = wmap._band_spacing()
        wmap.blocking_cells = []
        wmap._build_geometry(0.25)
        self.assertAlmostEqual(
            self._first_band(wmap, spacing)["strength"], 1.0
        )

        source["render_strength"] = 0.5
        wmap._build_geometry(0.25)
        strength = self._first_band(wmap, spacing)["strength"]
        self.assertLess(strength, 1.0)
        self.assertGreater(strength, 0.9)

        for _ in range(200):
            wmap._build_geometry(0.25)

        self.assertAlmostEqual(
            self._first_band(wmap, spacing)["strength"], 0.5, delta=0.002
        )

    def test_band_strength_rises_faster_than_it_falls(self):
        # Appearance is deliberately quicker than disappearance: a
        # rising target eases over the short rise transition, a
        # falling one over the full band transition.
        wmap, source = self._blocked_map()
        spacing = wmap._band_spacing()
        wmap.blocking_cells = []
        wmap._build_geometry(0.25)

        source["render_strength"] = 0.5

        for _ in range(200):
            wmap._build_geometry(0.25)

        self.assertAlmostEqual(
            self._first_band(wmap, spacing)["strength"], 0.5, delta=0.002
        )

        source["render_strength"] = 1.0
        wmap._build_geometry(2.0)
        strength = self._first_band(wmap, spacing)["strength"]
        # Rise alpha over 2 s is ~0.49 (vs. ~0.22 falling): most of
        # the gap closes in one step, without snapping to full.
        self.assertGreater(strength, 0.70)
        self.assertLess(strength, 0.80)

        for _ in range(100):
            wmap._build_geometry(0.25)

        self.assertAlmostEqual(
            self._first_band(wmap, spacing)["strength"], 1.0, delta=0.002
        )

    def test_new_bands_fade_in_over_the_short_window(self):
        # Zones with no predecessor grow in over the short fade-in
        # window (not the 12 s ghost fade-out): after 2 s of builds
        # they are already well past the old window's level.
        wmap, source = self._blocked_map()
        spacing = wmap._band_spacing()
        wmap.blocking_cells = []
        wmap.regional_sources = []
        wmap._build_geometry(0.25)
        self.assertEqual(wmap.wave_bands, [])

        wmap.regional_sources = [source]

        for _ in range(8):
            wmap._build_geometry(0.25)

        band = self._first_band(wmap, spacing)
        self.assertIsNotNone(band)
        # Well past what the old 12 s fade-in window would show here
        # (~0.04), without having snapped to full.
        self.assertGreater(band["strength"], 0.15)
        self.assertLess(band["strength"], 1.0)

        for _ in range(100):
            wmap._build_geometry(0.25)

        self.assertAlmostEqual(
            self._first_band(wmap, spacing)["strength"], 1.0, delta=0.002
        )

    def test_merged_band_centre_glides_when_winners_flip(self):
        # Two overlapping trains merge into one band at the stronger
        # train's centre. When their strengths cross (one fading, one
        # promoting), the merged centre must glide between them, not
        # teleport in the tick the winner flips.
        wmap = self._map_with_wind()
        wmap.wind_to_bearing_degrees = 90.0
        wmap.wind_speed_mps = 15.0
        first = wmap._new_source(self._candidate(east_m=0.0))
        second = wmap._new_source(self._candidate(east_m=1500.0))
        first["state"] = second["state"] = "active"
        first["render_strength"] = 1.0
        second["render_strength"] = 0.9
        wmap.regional_sources = [first, second]
        wmap.blocking_cells = []
        wmap.blocking_sorted = True

        def first_lift_east():
            return min(
                band["center_east_m"]
                for band in wmap.wave_bands
                if band["kind"] == "Lift"
            )

        wmap._build_geometry(0.25)
        before = first_lift_east()

        first["render_strength"] = 0.9
        second["render_strength"] = 1.0
        wmap._build_geometry(0.25)
        after_one_tick = first_lift_east()

        self.assertGreater(after_one_tick, before)
        self.assertLess(after_one_tick, before + 300.0)

        for _ in range(200):
            wmap._build_geometry(0.25)

        self.assertAlmostEqual(
            first_lift_east(), before + 1500.0, delta=5.0
        )

    def test_blocking_onset_fades_far_bands_as_ghosts(self):
        # A blocker appearing beyond the first band cuts the far
        # bands from the rebuilt geometry at once; the emitted ones
        # must fade out in place instead of vanishing in that tick.
        wmap, _source = self._blocked_map()
        spacing = wmap._band_spacing()
        wmap.blocking_cells = []
        wmap._build_geometry(0.25)
        wmap._build_geometry(0.25)
        far_before = self._band_at(wmap, wmap.wave_bands, "Lift", 3.0 * spacing)
        self.assertIsNotNone(far_before)

        wmap.blocking_cells = [(3000.0, 2.5 * spacing, 0.0)]
        wmap._build_geometry(0.25)
        far_ghost = self._band_at(wmap, wmap.wave_bands, "Lift", 3.0 * spacing)
        self.assertIsNotNone(far_ghost)
        self.assertTrue(far_ghost.get("_ghost"))
        self.assertLess(far_ghost["strength"], far_before["strength"])
        self.assertGreater(far_ghost["strength"], 0.9 * far_before["strength"])

        # The stronger ghost takes longer than the plain fade to go.
        for _ in range(120):
            wmap._build_geometry(0.25)

        self.assertIsNone(
            self._band_at(wmap, wmap.wave_bands, "Lift", 3.0 * spacing)
        )
        self.assertIsNotNone(
            self._band_at(wmap, wmap.wave_bands, "Lift", spacing)
        )

    def test_band_half_length_glides_to_new_measurement(self):
        # A re-detected ridge hands its source a new half-length
        # (e.g. the scan-edge truncation flip between the measured
        # span and the maximum); the band ends must glide there.
        wmap, source = self._blocked_map()
        wmap.blocking_cells = []
        source["half_length_m"] = 8000.0
        wmap._build_geometry(0.25)
        self.assertAlmostEqual(
            wmap.wave_bands[0]["half_length_m"], 8000.0
        )

        source["half_length_m"] = 1500.0
        wmap._build_geometry(0.25)
        self.assertLess(wmap.wave_bands[0]["half_length_m"], 8000.0)
        self.assertGreater(wmap.wave_bands[0]["half_length_m"], 7000.0)

        for _ in range(300):
            wmap._build_geometry(0.25)

        self.assertAlmostEqual(
            wmap.wave_bands[0]["half_length_m"], 1500.0, delta=2.0
        )

    def test_downwind_crest_breaks_upwind_train(self):
        # A second ridge of similar height is below the raw
        # crest+150 m blocking threshold, but as a detected crest it
        # must still end the upwind train (and force its own lee wave).
        wmap = self._map_with_wind()
        wmap.wind_to_bearing_degrees = 90.0
        wmap.wind_speed_mps = 15.0
        upwind = wmap._new_source(self._candidate(crest_m=2000.0))
        downwind = wmap._new_source(
            self._candidate(east_m=8000.0, crest_m=1900.0)
        )
        for source in (upwind, downwind):
            source["state"] = "active"
            source["render_strength"] = 1.0
        wmap.regional_sources = [upwind, downwind]
        wmap.blocking_cells = []
        wmap.blocking_sorted = True

        wmap._build_geometry(2.0)

        centers = [band["center_east_m"] for band in wmap.wave_bands]
        spacing = wmap._band_spacing()
        self.assertIn(spacing, centers)
        self.assertNotIn(2.0 * spacing, centers)
        self.assertAlmostEqual(
            upwind["blocked_downwind_m"], 8000.0, places=3
        )
        self.assertEqual(downwind["blocked_downwind_m"], float("inf"))

    def _two_ridge_map(
        self,
        separation_spacings,
        up_strength=1.0,
        down_strength=0.2,
    ):
        # Two parallel active crests, the second
        # ``separation_spacings`` band spacings downwind of the first,
        # with no raw blocking terrain.
        wmap = self._map_with_wind()
        wmap.wind_to_bearing_degrees = 90.0
        wmap.wind_speed_mps = 15.0
        spacing = wmap._band_spacing()
        upwind = wmap._new_source(self._candidate(crest_m=2000.0))
        downwind = wmap._new_source(
            self._candidate(
                east_m=separation_spacings * spacing, crest_m=1900.0
            )
        )
        upwind["state"] = downwind["state"] = "active"
        upwind["render_strength"] = up_strength
        downwind["render_strength"] = down_strength
        wmap.regional_sources = [upwind, downwind]
        wmap.blocking_cells = []
        wmap.blocking_sorted = True
        return wmap, upwind, downwind, spacing

    def _band_at(self, wmap, zones, kind, center_east_m):
        return next(
            (
                zone
                for zone in zones
                if zone["kind"] == kind
                and abs(zone["center_east_m"] - center_east_m) < 0.01
            ),
            None,
        )

    def test_crest_a_wavelength_downwind_reforces_upwind_train(self):
        # The downstream crest still breaks the upwind train (no band
        # at the crest itself), but being exactly one wavelength
        # (two band spacings) downwind it is re-forced by the incoming
        # wave: its bands gain the upwind train's decayed contribution
        # on top of its own weak forcing.
        wmap, upwind, downwind, spacing = self._two_ridge_map(2.0)

        wmap._build_geometry(2.0)

        self.assertAlmostEqual(
            upwind["blocked_downwind_m"], 2.0 * spacing, places=3
        )
        self.assertEqual(downwind["blocked_downwind_m"], float("inf"))
        self.assertIsNotNone(
            self._band_at(wmap, wmap.wave_bands, "Lift", spacing)
        )
        # The upwind Sink that would sit on the downstream crest.
        self.assertIsNone(
            self._band_at(wmap, wmap.wave_bands, "Sink", 2.0 * spacing)
        )

        # Downwind forcing 0.2 plus the upwind train decayed by one
        # wavelength: 0.2 + 1.0 * 0.72 = 0.92, for both bands of the
        # first wavelength...
        for kind, center in (("Lift", 3.0), ("Sink", 4.0)):
            band = self._band_at(
                wmap, wmap.wave_bands, kind, center * spacing
            )
            self.assertIsNotNone(band)
            self.assertAlmostEqual(band["strength"], 0.92, places=6)

        # ...decaying for the second wavelength, exactly as the
        # upwind train itself would have at those positions.
        for kind, center in (("Lift", 5.0), ("Sink", 6.0)):
            band = self._band_at(
                wmap, wmap.wave_bands, kind, center * spacing
            )
            self.assertIsNotNone(band)
            self.assertAlmostEqual(
                band["strength"], 0.2 * 0.72 + 0.72**2, places=6
            )

        # Past the upwind train's sixth band there is nothing left to
        # hand over: only the downstream forcing, decayed twice.
        band = self._band_at(wmap, wmap.wave_bands, "Lift", 7.0 * spacing)
        self.assertIsNotNone(band)
        self.assertAlmostEqual(band["strength"], 0.2 * 0.72**2, places=6)

        # Rotors under the re-forced crests are reinforced too.
        rotor = self._band_at(
            wmap, wmap.rotor_zones, "Rotor", 3.5 * spacing
        )
        self.assertIsNotNone(rotor)
        self.assertAlmostEqual(rotor["strength"], 0.92, places=6)

        # Re-forcing never exceeds the single-ridge strength envelope.
        # (Emitted strengths ease toward their targets, so settle.)
        downwind["render_strength"] = 0.5

        for _ in range(30):
            wmap._build_geometry(2.0)

        band = self._band_at(wmap, wmap.wave_bands, "Lift", 3.0 * spacing)
        self.assertIsNotNone(band)
        self.assertAlmostEqual(band["strength"], 1.0, places=6)

    def test_near_wavelength_crest_reforces_with_phase_weighting(self):
        # A quarter spacing (an eighth of a wavelength, 45 degrees)
        # past one wavelength: still in phase overall, but the
        # handover is weighted by cos(45 deg), not the full strength.
        wmap, upwind, _downwind, spacing = self._two_ridge_map(2.25)

        wmap._build_geometry(2.0)

        self.assertAlmostEqual(
            upwind["blocked_downwind_m"], 2.25 * spacing, places=3
        )
        self.assertIsNone(
            self._band_at(wmap, wmap.wave_bands, "Sink", 2.0 * spacing)
        )
        band = self._band_at(
            wmap, wmap.wave_bands, "Lift", 3.25 * spacing
        )
        self.assertIsNotNone(band)
        self.assertAlmostEqual(
            band["strength"],
            0.2 + 0.72 * math.cos(math.pi * 0.25),
            places=6,
        )

    def test_out_of_phase_crest_keeps_plain_handover(self):
        # Three spacings is one and a half wavelengths: the incoming
        # wave arrives crest-on-trough at the downstream ridge, so it
        # hands over nothing -- the downstream crest forces its own
        # wave at its own strength only, as before.
        wmap, upwind, downwind, spacing = self._two_ridge_map(3.0)

        wmap._build_geometry(2.0)

        self.assertAlmostEqual(
            upwind["blocked_downwind_m"], 3.0 * spacing, places=3
        )
        self.assertEqual(downwind["blocked_downwind_m"], float("inf"))
        self.assertIsNotNone(
            self._band_at(wmap, wmap.wave_bands, "Sink", 2.0 * spacing)
        )
        self.assertIsNone(
            self._band_at(wmap, wmap.wave_bands, "Lift", 3.0 * spacing)
        )
        band = self._band_at(wmap, wmap.wave_bands, "Lift", 4.0 * spacing)
        self.assertIsNotNone(band)
        self.assertAlmostEqual(band["strength"], 0.2, places=6)

    def test_train_cut_off_before_crest_does_not_reforce_it(self):
        # Raw high terrain half a spacing downwind breaks the upwind
        # train long before it reaches the (in-phase) downstream
        # crest, so there is no incoming wave to hand over.
        wmap, upwind, _downwind, spacing = self._two_ridge_map(2.0)
        wmap.blocking_cells = [(3000.0, 0.5 * spacing, 0.0)]

        for _ in range(4):
            wmap._build_geometry(2.0)

        # The upwind source is established (render 1.0), so its
        # first-band confirm holds the unblocked geometry for 30 s;
        # settle past it (and past the merged band's strength easing
        # down to the downstream-only value) before asserting either.
        for _ in range(60):
            wmap._build_geometry(2.0)

        self.assertAlmostEqual(
            upwind["blocked_downwind_m"], 0.5 * spacing, places=3
        )
        band = self._band_at(wmap, wmap.wave_bands, "Lift", 3.0 * spacing)
        self.assertIsNotNone(band)
        self.assertAlmostEqual(band["strength"], 0.2, places=6)

    def _probe_map(self, terrain_class):
        wmap = self._map_with_wind()
        cell = {
            "latitude": 47.0,
            "longitude": 11.0,
            "east_m": 0.0,
            "north_m": 0.0,
            "sample": None,
            "attempted": False,
            "attempts": 0,
        }
        wmap.regional_cells = {(0, 0): cell}
        wmap.regional_keys = [(0, 0)]
        wmap.regional_next = 0
        wmap.regional_scan_complete = False
        view = {
            "east_m": 0.0,
            "north_m": 0.0,
            "attempted": False,
            "valid": False,
        }
        wmap.scan_visual_by_key = {(0, 0): view}
        wmap.scan_visual_cells = [view]
        return wmap, cell, terrain_class()

    def test_missed_probe_is_retried_not_written_off(self):
        class FlakyTerrain:
            available = True

            def __init__(self):
                self.calls = 0

            def sample_location(self, latitude, longitude, altitude):
                self.calls += 1
                if self.calls < 2:
                    return None

                return {"elevation_msl_m": 1000.0, "is_wet": False}

        wmap, cell, terrain = self._probe_map(FlakyTerrain)

        completed = False
        for _ in range(3):
            completed = wmap._probe_pending_cells(terrain, 1000.0)
            if completed:
                break

        self.assertTrue(completed)
        self.assertTrue(cell["attempted"])
        self.assertIsNotNone(cell["sample"])

    def test_permanently_missing_probe_settles_after_retry_budget(self):
        class MissingTerrain:
            available = True

            def sample_location(self, latitude, longitude, altitude):
                return None

        wmap, cell, terrain = self._probe_map(MissingTerrain)

        for _ in range(5):
            wmap._probe_pending_cells(terrain, 1000.0)

        self.assertTrue(cell["attempted"])
        self.assertEqual(cell["attempts"], WAVE_REGIONAL_PROBE_MAX_ATTEMPTS)
        self.assertTrue(wmap.regional_scan_complete)

    def test_candidate_on_fading_source_revives_it(self):
        wmap = self._map_with_wind()
        source = wmap._new_source(self._candidate(crest_m=1500.0))
        source["state"] = "active"
        source["render_strength"] = 0.8
        wmap.regional_sources = [source]
        wmap._begin_fade(source)

        wmap._update_sources([self._candidate(crest_m=1800.0)], 1.0)

        self.assertEqual(len(wmap.regional_sources), 1)
        self.assertIs(wmap.regional_sources[0], source)
        self.assertEqual(source["state"], "active")
        self.assertFalse(source["removing"])
        self.assertEqual(source["render_strength"], 0.8)
        self.assertEqual(source["crest_elevation_msl_m"], 1800.0)

    def test_confirming_candidate_updates_source_crest_shape(self):
        wmap = self._map_with_wind()
        source = wmap._new_source(self._candidate())
        wmap.regional_sources = [source]
        crest_shape = ((-1500.0, 0.0, 1.0), (0.0, 500.0, 1.0), (1500.0, 0.0, 1.0))

        wmap._update_sources(
            [self._candidate(crest_shape=crest_shape)], 1.0
        )

        self.assertIs(wmap.regional_sources[0], source)
        self.assertEqual(source["crest_shape"], crest_shape)

        # A candidate without a shape does not wipe the known one.
        wmap._update_sources([self._candidate()], 1.0)

        self.assertEqual(source["crest_shape"], crest_shape)

    def test_distance_expired_source_is_not_revived(self):
        wmap = self._map_with_wind()
        source = wmap._new_source(self._candidate())
        source["state"] = "active"
        wmap.regional_sources = [source]
        wmap._begin_fade(source, revivable=False)

        wmap._update_sources([self._candidate()], 1.0)

        self.assertEqual(len(wmap.regional_sources), 2)

    def test_merge_fades_weaker_of_overlapping_sources(self):
        wmap = self._map_with_wind()
        strong = wmap._new_source(self._candidate(crest_m=1500.0))
        weak = wmap._new_source(self._candidate(east_m=100.0, crest_m=1900.0))
        strong["state"] = weak["state"] = "active"
        strong["confidence"] = 1.0
        weak["confidence"] = 0.5
        far = wmap._new_source(self._candidate(east_m=9000.0))
        far["state"] = "active"
        far["confidence"] = 0.2
        wmap.regional_sources = [weak, strong, far]

        wmap._merge_overlapping_sources()

        self.assertEqual(strong["state"], "active")
        self.assertEqual(weak["state"], "fading")
        self.assertTrue(weak["removing"])
        # Revivable: if the keeper later dies, the loser can resume
        # instead of the ridge re-promoting from candidate.
        self.assertEqual(weak["faded_from"], "active")
        self.assertEqual(far["state"], "active")


    def test_missed_active_source_fades_and_is_revivable(self):
        from updraft.constants import WAVE_SOURCE_MISSING_GRACE_SECONDS

        wmap = self._map_with_wind()
        source = wmap._new_source(self._candidate())
        source["state"] = "active"
        wmap.regional_sources = [source]

        wmap._miss_source(source, WAVE_SOURCE_MISSING_GRACE_SECONDS + 1.0)

        self.assertEqual(source["state"], "fading")
        self.assertTrue(source["removing"])
        self.assertEqual(source["faded_from"], "active")
        self.assertGreater(source["crossfade_remaining_seconds"], 0.0)

    def test_missed_candidate_fades_only_at_zero_confidence(self):
        wmap = self._map_with_wind()
        source = wmap._new_source(self._candidate())
        source["confidence"] = 1.0

        wmap._miss_source(source, 0.1)
        self.assertEqual(source["state"], "candidate")

        wmap._miss_source(source, 1000.0)
        self.assertEqual(source["state"], "fading")
        self.assertEqual(source["faded_from"], "candidate")

    def test_active_source_outside_scan_coasts_through_missed_detections(self):
        # A crest outside the scanned window cannot be detected, so
        # it must not accumulate misses: an established wave far
        # upwind (glider riding its far bands) coasts instead of
        # fading under the pilot. Candidates still miss normally.
        wmap = self._map_with_wind()
        wmap.regional_bounds = (-20, 20, -20, 20)

        source = wmap._new_source(self._candidate(east_m=30000.0))
        source["state"] = "active"
        source["confidence"] = 1.0
        wmap.regional_sources = [source]

        wmap._update_sources([], 10.0)

        self.assertEqual(source["state"], "active")
        self.assertFalse(source["removing"])
        self.assertEqual(source["missing_seconds"], 0.0)
        self.assertAlmostEqual(source["confidence"], 1.0)

        inside = wmap._new_source(self._candidate(east_m=0.0))
        inside["state"] = "active"
        inside["confidence"] = 1.0
        wmap.regional_sources = [inside]

        wmap._update_sources([], 10.0)

        self.assertEqual(inside["missing_seconds"], 10.0)
        self.assertAlmostEqual(inside["confidence"], 0.6)
        self.assertEqual(inside["state"], "active")

        candidate = wmap._new_source(self._candidate(east_m=30000.0))
        candidate["confidence"] = 1.0
        wmap.regional_sources = [candidate]

        wmap._update_sources([], 10.0)

        self.assertEqual(candidate["missing_seconds"], 10.0)

    def test_established_source_holds_through_long_ineligible_stretch(self):
        # With the environment gate open, an established source at
        # full render holds through ineligible stretches far longer
        # than the base grace. A measurement-driven gate closure
        # (wind spread) holds the same way — the wave itself was not
        # contradicted — while a storm closure (cumulonimbus) keeps
        # only the base grace, so storms still shut it down promptly.
        wmap = self._map_with_wind()
        wmap.environment_eligible = True

        def established_source():
            source = wmap._new_source(self._candidate())
            source["state"] = "active"
            source["render_strength"] = 1.0
            source["wind_eligible"] = False
            return source

        source = established_source()
        wmap.regional_sources = [source]

        for _ in range(80):  # 20 s > base grace of 15 s
            wmap._update_render_strengths(0.25)

        self.assertAlmostEqual(source["render_strength"], 1.0)

        for _ in range(400):  # 120 s total: past the extended grace
            wmap._update_render_strengths(0.25)

        self.assertLess(source["render_strength"], 0.75)
        self.assertGreater(source["render_strength"], 0.0)

        wmap.environment_eligible = False
        wmap.environment_close_category = "wind_speed_spread"
        spread_source = established_source()
        wmap.regional_sources = [spread_source]

        for _ in range(80):  # 20 s: held like an open gate
            wmap._update_render_strengths(0.25)

        self.assertAlmostEqual(spread_source["render_strength"], 1.0)

        wmap.environment_close_category = "cumulonimbus"
        storm_source = established_source()
        wmap.regional_sources = [storm_source]

        for _ in range(80):  # 20 s: base grace + 5 s of fade
            wmap._update_render_strengths(0.25)

        self.assertLess(storm_source["render_strength"], 0.9)

    def test_matching_falls_back_to_crest_line_when_bearing_disagrees(self):
        # The bearing estimate jumps when a wind veer re-partitions
        # crest lines or the scan clips a different ridge segment.
        # A cross/along match on the same crest line is still the
        # same ridge: prefer bearing agreement, but fall back to it
        # instead of missing an established source outright.
        wmap = self._map_with_wind()
        source = wmap._new_source(self._candidate())

        def offset_candidate(east_m, bearing_degrees):
            candidate = self._candidate()
            candidate["bearing_degrees"] = bearing_degrees
            candidate["longitude"] = 11.0 + east_m / (
                111320.0 * math.cos(math.radians(47.0))
            )
            return candidate

        misaligned = offset_candidate(100.0, 60.0)
        aligned = offset_candidate(500.0, 10.0)

        self.assertIs(
            wmap._nearest_matching_candidate(source, [misaligned], set()),
            misaligned,
        )
        self.assertIs(
            wmap._nearest_matching_candidate(
                source, [misaligned, aligned], set()
            ),
            aligned,
        )

    def test_established_source_geometry_is_frozen_on_confirm(self):
        # Terrain does not change: once a source is active and
        # rendering substantially, per-detection candidate variations
        # must not morph its strength/geometry. Confidence and pose
        # relocation logic still update.
        wmap = self._map_with_wind()
        source = wmap._new_source(self._candidate())
        source["state"] = "active"
        source["render_strength"] = 0.5
        source["terrain_strength"] = 0.8
        source["half_length_m"] = 2500.0
        source["score"] = 42.0

        candidate = self._candidate(east_m=100.0)
        candidate["terrain_strength"] = 0.2
        candidate["half_length_m"] = 6000.0
        candidate["score"] = 999.0

        wmap._confirm_source(source, candidate, 1.0)

        self.assertEqual(source["terrain_strength"], 0.8)
        self.assertEqual(source["half_length_m"], 2500.0)
        self.assertEqual(source["score"], 42.0)
        self.assertGreater(source["confidence"], 0.0)

    def test_relocation_confirmed_source_refreshes_geometry(self):
        wmap = self._map_with_wind()
        source = wmap._new_source(self._candidate())
        source["state"] = "active"
        source["render_strength"] = 0.5
        source["terrain_strength"] = 0.8
        source["half_length_m"] = 2500.0

        candidate = self._candidate(east_m=2000.0)
        candidate["terrain_strength"] = 0.2
        candidate["half_length_m"] = 6000.0

        for _ in range(4):
            wmap._confirm_source(source, candidate, 10.0)

        self.assertEqual(source["terrain_strength"], 0.2)
        self.assertEqual(source["half_length_m"], 6000.0)
        self.assertEqual(source["target_east_m"], 2000.0)

    def test_source_eligibility_uses_smoothed_wind(self):
        # A raw wind sample jump (sampler switching site) must not
        # flap eligibility in one tick: eligibility follows the
        # smoothed geometry wind, which takes seconds to follow.
        wmap = WaveMap()
        wmap.environment_eligible = True
        wmap.environment_message = "steady"
        wmap.wind_to_bearing_degrees = 90.0
        wmap.wind_speed_mps = 15.0
        wmap._advance_band_spacing(0.25)

        source = self._eligible_source(wmap, 0.0)
        self.assertTrue(source["wind_eligible"])

        wmap.wind_speed_mps = 0.0
        wmap.wind_to_bearing_degrees = 0.0
        wmap._advance_band_spacing(0.25)
        wmap._set_source_eligibility(source)
        self.assertTrue(source["wind_eligible"])

        for _ in range(200):
            wmap._advance_band_spacing(0.25)

        wmap._set_source_eligibility(source)
        self.assertFalse(source["wind_eligible"])

    def test_candidate_overlapping_active_source_creates_nothing(self):
        wmap = self._map_with_wind()
        active = wmap._new_source(self._candidate())
        active["state"] = "active"
        fading = wmap._new_source(self._candidate(east_m=50.0))
        fading["state"] = "active"
        wmap.regional_sources = [active, fading]
        wmap._begin_fade(fading)

        wmap._update_sources([self._candidate(east_m=100.0)], 1.0)

        self.assertEqual(len(wmap.regional_sources), 2)
        self.assertTrue(fading["removing"])

    def test_revive_respects_source_cap(self):
        from updraft.constants import WAVE_MAX_SOURCES

        wmap = self._map_with_wind()
        sources = []
        for index in range(WAVE_MAX_SOURCES):
            source = wmap._new_source(
                self._candidate(east_m=20000.0 * (index + 1))
            )
            source["state"] = "active"
            source["confidence"] = 1.0
            sources.append(source)
        fading = wmap._new_source(self._candidate())
        fading["state"] = "active"
        wmap.regional_sources = sources + [fading]
        wmap._begin_fade(fading)

        wmap._update_sources([self._candidate()], 1.0)

        self.assertTrue(fading["removing"])
        self.assertEqual(fading["state"], "fading")

    def test_merge_leaves_fading_sources_alone(self):
        wmap = self._map_with_wind()
        live = wmap._new_source(self._candidate())
        live["state"] = "active"
        fading = wmap._new_source(self._candidate(east_m=50.0))
        fading["state"] = "active"
        wmap.regional_sources = [live, fading]
        wmap._begin_fade(fading)

        wmap._merge_overlapping_sources()

        self.assertEqual(live["state"], "active")
        self.assertEqual(fading["faded_from"], "active")

    def test_merge_prefers_active_over_candidate(self):
        wmap = self._map_with_wind()
        candidate = wmap._new_source(self._candidate())
        candidate["confidence"] = 1.0
        active = wmap._new_source(self._candidate(east_m=50.0))
        active["state"] = "active"
        active["confidence"] = 0.1
        wmap.regional_sources = [candidate, active]

        wmap._merge_overlapping_sources()

        self.assertEqual(active["state"], "active")
        self.assertEqual(candidate["state"], "fading")

    def test_regional_flight_never_leaves_overlapping_live_sources(self):
        wmap = WaveMap()
        weather = make_wave_weather()
        terrain = RidgeTerrain()

        self._run_wave_flight(wmap, terrain, weather)

        live = [
            source
            for source in wmap.regional_sources
            if not source["removing"]
        ]
        for first in live:
            for second in live:
                if first is not second:
                    self.assertFalse(
                        wmap._source_footprints_overlap(first, second)
                    )

    def test_isolated_peak_wave_is_no_longer_than_its_crest(self):
        wmap = WaveMap()
        weather = make_wave_weather()
        terrain = ConeTerrain()
        lat = 47.0 + 4000.0 / 111320.0

        for _ in range(1500):
            wmap.update(lat, 11.0, 3500.0, 3000.0, terrain, weather, elapsed_seconds=1.0)

        self.assertTrue(wmap.regional_scan_complete)
        self.assertTrue(wmap.regional_sources)

        for source in wmap.regional_sources:
            self.assertLess(source["half_length_m"] * 2.0, 8000.0)

    def test_peak_at_edge_of_scan_keeps_short_wave(self):
        # Flying past a lone peak puts it at the edge of the scanned
        # region; it must not be treated as a ridge running off the map.
        wmap = WaveMap()
        weather = make_wave_weather()
        terrain = ConeTerrain()
        east_m = -20000.0

        for _ in range(3600):
            lon = 11.0 + math.degrees(east_m / (6371000.0 * math.cos(math.radians(47.0))))
            wmap.update(47.0 + 300.0 / 111320.0, lon, 3500.0, 3000.0, terrain, weather, elapsed_seconds=0.25)
            east_m += 10.0

            for source in wmap.regional_sources:
                self.assertLess(source["half_length_m"] * 2.0, 8000.0)

        self.assertTrue(wmap.regional_sources)

    def _crest_lines(self, rows, drop=300.0, elevation=2000.0):
        # Crest cells of a north-south ridge for a wind blowing east:
        # one cell per row, rows 500 m apart.
        return {
            row: [(drop, 0.0, 0, row, elevation)]
            for row in rows
        }

    def _crest_map(self):
        wmap = self._map_with_wind()
        wmap.wind_to_bearing_degrees = 90.0
        wmap.wind_speed_mps = 15.0
        wmap.regional_bounds = (-40, 40, -40, 40)
        return wmap

    def test_crest_chain_bridges_a_saddle(self):
        wmap = self._crest_map()
        rows = list(range(-8, 0)) + list(range(3, 11))  # 3 rows missing

        candidates = wmap._crest_runs(self._crest_lines(rows))

        self.assertEqual(len(candidates), 1)
        self.assertAlmostEqual(candidates[0]["span_m"], 9000.0, delta=100.0)

    def test_crest_chain_stops_at_a_wide_gap(self):
        wmap = self._crest_map()
        rows = list(range(-8, 0)) + list(range(8, 16))  # 8 rows missing

        candidates = wmap._crest_runs(self._crest_lines(rows))

        self.assertEqual(len(candidates), 2)

    def test_crest_band_scales_with_the_ridge_relief(self):
        wmap = self._crest_map()
        elevations = [1600.0, 2000.0, 2000.0, 2000.0, 1600.0]

        def run(drop):
            return [
                (drop, 0.0, 0, row, elevation)
                for row, elevation in enumerate(elevations)
            ]

        # 400 m dips are within half the relief of a 1000 m ridge...
        self.assertEqual(len(wmap._crest_segment(run(1000.0))), 5)
        # ...but not within the 300 m minimum band of a low ridge.
        self.assertEqual(len(wmap._crest_segment(run(100.0))), 3)

    def test_span_strength_is_relative_to_the_wavelength(self):
        wmap = self._crest_map()
        wavelength_m = 2.0 * wmap._band_spacing()

        long_ridge = wmap._terrain_strength(900.0, wavelength_m)
        longer_ridge = wmap._terrain_strength(900.0, 3.0 * wavelength_m)
        lone_peak = wmap._terrain_strength(900.0, 0.25 * wavelength_m)
        tiny_peak = wmap._terrain_strength(900.0, 0.0)

        self.assertAlmostEqual(long_ridge, 1.0)
        self.assertAlmostEqual(longer_ridge, 1.0)
        self.assertGreater(lone_peak, 0.6)
        self.assertLess(lone_peak, 1.0)
        self.assertAlmostEqual(tiny_peak, 0.6)

    def test_isolated_peak_keeps_most_of_its_strength(self):
        wmap = WaveMap()
        weather = make_wave_weather()
        lat = 47.0 + 4000.0 / 111320.0

        for _ in range(1500):
            wmap.update(lat, 11.0, 3500.0, 3000.0, ConeTerrain(), weather, elapsed_seconds=1.0)

        self.assertTrue(wmap.regional_sources)
        self.assertGreaterEqual(wmap.regional_sources[0]["terrain_strength"], 0.6)

    def _grouped_map(self, *placements):
        # Each placement is (east_m, north_m, bearing_degrees); every
        # ridge is a 2 km crest with 900 m of relief.
        wmap = self._map_with_wind()
        wmap.wind_speed_mps = 15.0

        for east_m, north_m, bearing in placements:
            candidate = self._candidate(east_m, north_m)
            candidate.update(
                span_m=2000.0,
                mean_drop_m=900.0,
                bearing_degrees=bearing,
                terrain_strength=wmap._terrain_strength(900.0, 2000.0),
            )
            wmap.regional_sources.append(wmap._new_source(candidate))

        wmap._assess_source_groups()
        return wmap

    def test_ridges_in_a_line_strengthen_each_other(self):
        alone = self._grouped_map((0.0, 0.0, 0.0)).regional_sources[0]
        chain = self._grouped_map(
            (0.0, 0.0, 0.0),
            (0.0, 5000.0, 0.0),
            (800.0, 10000.0, 5.0),
        ).regional_sources

        self.assertEqual({s["group_size"] for s in chain}, {3})
        self.assertEqual({s["group_span_m"] for s in chain}, {6000.0})
        self.assertGreater(chain[0]["terrain_strength"], alone["terrain_strength"])

    def test_ridges_far_apart_or_crossed_are_not_grouped(self):
        far_along = self._grouped_map((0.0, 0.0, 0.0), (0.0, 12000.0, 0.0))
        far_across = self._grouped_map((0.0, 0.0, 0.0), (9000.0, 0.0, 0.0))
        crossed = self._grouped_map((0.0, 0.0, 0.0), (0.0, 4000.0, 90.0))

        for wmap in (far_along, far_across, crossed):
            self.assertEqual(
                {s["group_size"] for s in wmap.regional_sources}, {1}
            )

    def test_fading_sources_do_not_join_a_group(self):
        wmap = self._grouped_map((0.0, 0.0, 0.0), (0.0, 4000.0, 0.0))
        wmap.regional_sources[1]["removing"] = True

        wmap._assess_source_groups()

        self.assertEqual(wmap.regional_sources[0]["group_size"], 1)

    def test_source_promotes_within_a_minute_at_plugin_tick_rate(self):
        # The plugin ticks every 0.25 s and detection runs only when the
        # aircraft enters a new 500 m cell, so promotion must follow
        # wall-clock time, not the number of ticks.
        wmap = WaveMap()
        weather = make_wave_weather()
        terrain = RidgeTerrain()
        lat = 47.0
        promoted_at = None

        for tick in range(int(300 / 0.25)):
            wmap.update(lat, 11.0, 2500.0, 1500.0, terrain, weather, elapsed_seconds=0.25)
            lat += 40.0 * 0.25 / 111320.0

            if promoted_at is None and any(
                s["state"] == "active" for s in wmap.regional_sources
            ):
                promoted_at = tick * 0.25

        self.assertIsNotNone(promoted_at)
        self.assertLess(promoted_at, 180.0)
        self.assertTrue(wmap.wave_bands)


if __name__ == "__main__":
    unittest.main()
