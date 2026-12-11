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


    def _candidate(self, east_m=0.0, north_m=0.0, crest_m=1500.0):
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
            "score": 1000.0,
            "terrain_strength": 0.5,
        }

    def _map_with_wind(self):
        wmap = WaveMap()
        wmap.reference_latitude = 47.0
        wmap.reference_longitude = 11.0
        return wmap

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
        self.assertNotIn("faded_from", weak)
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
