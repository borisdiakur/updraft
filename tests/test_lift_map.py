import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from updraft.lift_map import (
    lift_field,
    rotor_across,
    zone_centreline_cross,
    zone_containment_factor,
)
from updraft.settings import Settings

RANGE_M = 2000.0
CELL_M = 250.0


def cell_value(field, east_m, north_m):
    half = RANGE_M * 2.0 / CELL_M / 2.0
    column = int((east_m / CELL_M) + half)
    row = int((north_m / CELL_M) + half)
    return field.get((column, row), 0.0)


def thermal(east_m, north_m):
    return {
        "status": "Eligible",
        "relative_east_m": east_m,
        "relative_north_m": north_m,
        "core_radius_m": 400.0,
        "sink_ring_inner_radius_m": 540.0,
        "sink_ring_outer_radius_m": 900.0,
        "lifecycle_factor": 1.0,
        "thermal_height_agl_m": 100.0,
        "max_height_agl_m": 2000.0,
    }


def wave_band(kind, east_m, strength=1.0, shape=None):
    band = {
        "kind": kind,
        "strength": strength,
        "center_relative_east_m": east_m,
        "center_relative_north_m": 0.0,
        "bearing_degrees": 0.0,
        "half_length_m": 1500.0,
        "half_width_m": 300.0,
        "wind_east": 1.0,
        "wind_north": 0.0,
    }
    if shape is not None:
        band["shape"] = shape
    return band


class TestLiftField(unittest.TestCase):
    def setUp(self):
        self.settings = Settings()
        self.no_waves = types.SimpleNamespace(
            wave_bands=[], rotor_zones=[], altitude_factor=1.0
        )

    def field(self, thermals=(), wave_map=None):
        return lift_field(
            types.SimpleNamespace(candidates=list(thermals)),
            wave_map or self.no_waves,
            self.settings,
            500.0,
            RANGE_M,
            CELL_M,
        )

    def test_thermal_core_lifts_and_ring_sinks(self):
        field = self.field([thermal(0.0, 0.0)])
        self.assertGreater(cell_value(field, 0.0, 0.0), 0.5)
        self.assertLess(cell_value(field, 700.0, 0.0), 0.0)
        self.assertEqual(cell_value(field, 1500.0, 0.0), 0.0)

    def test_core_wins_over_a_neighbouring_sink_ring(self):
        alone = self.field([thermal(0.0, 0.0)])
        packed = self.field([thermal(0.0, 0.0), thermal(600.0, 0.0)])
        self.assertAlmostEqual(
            cell_value(alone, 0.0, 0.0), cell_value(packed, 0.0, 0.0)
        )

    def test_waves_add_to_thermals(self):
        waves = types.SimpleNamespace(
            wave_bands=[wave_band("Lift", 0.0), wave_band("Sink", 1000.0)],
            rotor_zones=[],
            altitude_factor=1.0,
        )
        thermal_only = self.field([thermal(0.0, 0.0)])
        combined = self.field([thermal(0.0, 0.0)], waves)
        self.assertGreater(
            cell_value(combined, 0.0, 0.0), cell_value(thermal_only, 0.0, 0.0)
        )
        self.assertLess(cell_value(combined, 1000.0, 0.0), 0.0)

    def test_nothing_without_thermals_or_waves(self):
        self.assertEqual(self.field(), {})

    def test_zone_containment_matches_point_inside_and_outside(self):
        band = wave_band("Lift", 0.0)
        self.assertGreater(zone_containment_factor(band, 0.0, 0.0), 0.9)
        self.assertEqual(zone_containment_factor(band, 2000.0, 0.0), 0.0)

    def test_shaped_zone_follows_bent_centreline(self):
        # Bearing 0: along is north, cross is east. The centreline bends
        # 1000 m east at the middle, far outside the 300 m half width.
        shape = ((-1500.0, 0.0, 1.0), (0.0, 1000.0, 1.0), (1500.0, 0.0, 1.0))
        band = wave_band("Lift", 0.0, shape=shape)

        # On the bend: inside the shaped zone, outside the rectangle.
        self.assertGreater(zone_containment_factor(band, 1000.0, 0.0), 0.9)
        # On the straight axis at the middle: inside the rectangle,
        # outside the shaped zone.
        self.assertEqual(zone_containment_factor(band, 0.0, 0.0), 0.0)
        # At the ends the shape rejoins the straight axis.
        self.assertGreater(zone_containment_factor(band, 0.0, -1400.0), 0.0)

    def test_shaped_zone_width_factor_narrows_the_zone(self):
        shape = ((-1500.0, 0.0, 0.3), (0.0, 0.0, 1.0), (1500.0, 0.0, 0.3))
        band = wave_band("Lift", 0.0, shape=shape)

        # Near the tapered end the effective half width is ~100 m, so a
        # point 200 m off the centreline is outside though the plain
        # rectangle (300 m) would contain it.
        self.assertEqual(zone_containment_factor(band, 200.0, 1400.0), 0.0)
        self.assertGreater(zone_containment_factor(band, 50.0, 1400.0), 0.0)

    def test_rotor_across_measures_from_centreline(self):
        shape = ((-1500.0, 0.0, 1.0), (0.0, 1000.0, 1.0), (1500.0, 0.0, 1.0))
        band = wave_band("Rotor", 0.0, shape=shape)

        # On the bend the point is on the centreline: across is zero,
        # where the straight-axis wind projection would saturate.
        self.assertAlmostEqual(rotor_across(band, 1000.0, 0.0), 0.0)
        cross, half_width = zone_centreline_cross(band, 1000.0, 0.0)
        self.assertAlmostEqual(cross, 0.0)
        self.assertAlmostEqual(half_width, 300.0)
        # Downwind of the bend (east is downwind here) is positive.
        self.assertAlmostEqual(rotor_across(band, 1300.0, 0.0), 1.0)

        # Shapeless zones keep the legacy centre projection.
        plain = wave_band("Rotor", 0.0)
        self.assertAlmostEqual(rotor_across(plain, 300.0, 0.0), 1.0)
        self.assertAlmostEqual(rotor_across(plain, -300.0, 0.0), -1.0)


if __name__ == "__main__":
    unittest.main()
