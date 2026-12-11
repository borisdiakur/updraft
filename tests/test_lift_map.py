import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from updraft.lift_map import lift_field, zone_containment_factor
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


def wave_band(kind, east_m, strength=1.0):
    return {
        "kind": kind,
        "strength": strength,
        "center_relative_east_m": east_m,
        "center_relative_north_m": 0.0,
        "bearing_degrees": 0.0,
        "half_length_m": 1500.0,
        "half_width_m": 300.0,
    }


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


if __name__ == "__main__":
    unittest.main()
