import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from updraft.solar import calculate_solar_position


class TestCalculateSolarPosition(unittest.TestCase):
    def test_invalid_inputs_return_none(self):
        self.assertIsNone(calculate_solar_position(91.0, 0.0, 80, 43200.0, 43200.0))
        self.assertIsNone(calculate_solar_position(-91.0, 0.0, 80, 43200.0, 43200.0))
        self.assertIsNone(calculate_solar_position(0.0, 181.0, 80, 43200.0, 43200.0))
        self.assertIsNone(calculate_solar_position(0.0, 0.0, -1, 43200.0, 43200.0))
        self.assertIsNone(calculate_solar_position(0.0, 0.0, 366, 43200.0, 43200.0))
        self.assertIsNone(calculate_solar_position(0.0, 0.0, 80, -1.0, 43200.0))
        self.assertIsNone(calculate_solar_position(0.0, 0.0, 80, 86400.0, 43200.0))
        self.assertIsNone(calculate_solar_position(0.0, 0.0, 80, 43200.0, 86400.0))

    def test_equator_equinox_noon_is_nearly_overhead(self):
        result = calculate_solar_position(
            latitude_degrees=0.0,
            longitude_degrees=0.0,
            day_index=79,
            local_time_seconds=12.0 * 3600.0,
            zulu_time_seconds=12.0 * 3600.0,
        )
        self.assertIsNotNone(result)
        self.assertEqual(result["day_of_year"], 80)
        self.assertGreater(result["elevation_degrees"], 85.0)
        self.assertGreaterEqual(result["azimuth_degrees"], 0.0)
        self.assertLess(result["azimuth_degrees"], 360.0)

    def test_midnight_has_negative_elevation(self):
        result = calculate_solar_position(
            latitude_degrees=47.0,
            longitude_degrees=11.0,
            day_index=171,
            local_time_seconds=0.0,
            zulu_time_seconds=23.0 * 3600.0,
        )
        self.assertIsNotNone(result)
        self.assertLess(result["elevation_degrees"], 0.0)

    def test_solstice_declination_signs(self):
        summer = calculate_solar_position(45.0, 0.0, 171, 43200.0, 43200.0)
        winter = calculate_solar_position(45.0, 0.0, 354, 43200.0, 43200.0)
        self.assertGreater(summer["declination_degrees"], 20.0)
        self.assertLess(winter["declination_degrees"], -20.0)


if __name__ == "__main__":
    unittest.main()
