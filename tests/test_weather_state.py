import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

if "XPPython3" not in sys.modules:
    _xp_pkg = types.ModuleType("XPPython3")
    _xp_pkg.xp = mock.MagicMock()
    sys.modules["XPPython3"] = _xp_pkg

from updraft.weather_state import WeatherState


def ridge_sample(speed=10.0, direction=270.0):
    return {
        "label": "Ridge proxy",
        "altitude_msl_m": 2000.0,
        "wind_speed_mps": speed,
        "wind_direction_degrees": direction,
    }


def wave_sample(
    speed=15.0,
    direction=270.0,
    altitude=3000.0,
    source_id=7,
):
    return {
        "label": "Wave reference",
        "altitude_msl_m": altitude,
        "wind_speed_mps": speed,
        "wind_direction_degrees": direction,
        "reference_source_id": source_id,
        "reference_latitude": 47.1,
        "reference_longitude": 11.2,
    }


def wave_reference(
    source_id=7,
    latitude=47.1,
    longitude=11.2,
    altitude=3000.0,
):
    return {
        "source_id": source_id,
        "latitude": latitude,
        "longitude": longitude,
        "altitude_msl_m": altitude,
    }


class TestWaveReferenceWind(unittest.TestCase):
    def setUp(self):
        self.state = WeatherState()

    def test_reference_sample_is_taken_at_the_ridge(self):
        self.state.wave_reference = wave_reference()
        calls = []

        def weather_at(latitude, longitude, altitude, label):
            calls.append((latitude, longitude, altitude, label))
            return types.SimpleNamespace(
                wind_dir_alt=270.0,
                wind_spd_alt=15.0,
            )

        self.state.get_weather_at_location = weather_at
        aircraft = types.SimpleNamespace(
            wind_dir_alt=250.0,
            wind_spd_alt=8.0,
        )

        samples = self.state.read_vertical_wind_samples(
            47.0,
            11.0,
            2500.0,
            aircraft,
        )

        wave = next(
            sample
            for sample in samples
            if sample["label"] == "Wave reference"
        )
        self.assertAlmostEqual(wave["wind_speed_mps"], 15.0)
        self.assertAlmostEqual(wave["wind_direction_degrees"], 270.0)
        self.assertEqual(wave["reference_source_id"], 7)
        self.assertEqual(
            calls[-1],
            (47.1, 11.2, 3000.0, "wave reference"),
        )

    def test_wave_reference_is_preferred_for_the_history(self):
        self.state.vertical_wind_samples = [
            ridge_sample(speed=8.0, direction=250.0),
            wave_sample(speed=15.0, direction=270.0),
        ]

        self.state.record_wave_wind_sample(1.0, 47.0, 11.0)

        entry = self.state.wave_wind_history[0]
        self.assertEqual(entry["label"], "Wave reference")
        self.assertAlmostEqual(entry["wind_speed_mps"], 15.0)
        self.assertAlmostEqual(entry["wind_direction_degrees"], 270.0)


class TestWaveWindHistory(unittest.TestCase):
    def setUp(self):
        self.state = WeatherState()
        self.state.vertical_wind_samples = [ridge_sample()]

    def record(
        self,
        speed=10.0,
        direction=270.0,
        latitude=47.0,
        longitude=11.0,
        elapsed=1.0,
        source_id=None,
        altitude=2000.0,
    ):
        if source_id is None:
            sample = ridge_sample(speed, direction)
        else:
            sample = wave_sample(
                speed,
                direction,
                altitude,
                source_id,
            )

        self.state.vertical_wind_samples = [sample]
        self.state.record_wave_wind_sample(
            elapsed,
            latitude,
            longitude,
        )

    def test_records_the_ridge_proxy_sample(self):
        self.record()

        self.assertEqual(len(self.state.wave_wind_history), 1)
        entry = self.state.wave_wind_history[0]
        self.assertAlmostEqual(entry["wind_speed_mps"], 10.0)
        self.assertAlmostEqual(entry["wind_direction_degrees"], 270.0)
        self.assertEqual(entry["label"], "Ridge proxy")

    def test_missing_ridge_sample_does_not_use_aircraft_wind(self):
        self.state.vertical_wind_samples = []
        self.state.wind_speed_mps = 25.0
        self.state.wind_direction_degrees = 90.0

        self.state.record_wave_wind_sample(1.0, 47.0, 11.0)

        self.assertEqual(self.state.wave_wind_history, [])
        self.assertAlmostEqual(
            self.state.wave_wind_history_age_seconds,
            1.0,
        )

    def test_single_weather_jump_is_kept_as_an_outlier(self):
        # One jumped sample does not restart the window: the gate's
        # robust spread trims it, and wiping the window on every
        # glitch would keep a wave from ever establishing at the
        # 1 Hz sampling some weather queries produce.
        self.record(speed=10.0)
        self.record(speed=20.0)

        self.assertEqual(len(self.state.wave_wind_history), 2)

    def test_sustained_weather_step_restarts_the_window(self):
        # Two samples in a row away from the last settled wind are a
        # new regime (weather reload), not an outlier.
        self.record(speed=10.0)
        self.record(speed=20.0)
        self.record(speed=21.0)

        self.assertEqual(len(self.state.wave_wind_history), 1)
        self.assertAlmostEqual(
            self.state.wave_wind_history[0]["wind_speed_mps"],
            21.0,
        )

    def test_weather_spike_returning_to_baseline_keeps_window(self):
        self.record(speed=10.0)
        self.record(speed=20.0)
        self.record(speed=10.0)

        self.assertEqual(len(self.state.wave_wind_history), 3)

    def test_single_direction_jump_is_kept_as_an_outlier(self):
        self.record(direction=270.0)
        self.record(direction=330.0)

        self.assertEqual(len(self.state.wave_wind_history), 2)

    def test_gradual_change_is_kept(self):
        self.record(speed=10.0, direction=270.0)
        self.record(speed=11.0, direction=274.0)

        self.assertEqual(len(self.state.wave_wind_history), 2)

    def test_reposition_restarts_the_window(self):
        self.record()
        # About 3.3 km north: a jump, not a flight path.
        self.record(latitude=47.03)

        self.assertEqual(len(self.state.wave_wind_history), 1)

    def test_stale_samples_age_out_when_no_sample_arrives(self):
        self.record()
        self.state.vertical_wind_samples = []

        for _ in range(31):
            self.state.record_wave_wind_sample(1.0, 47.0, 11.0)

        self.assertEqual(self.state.wave_wind_history, [])

    def test_changing_the_ridge_restarts_the_window(self):
        self.record(source_id=7)
        self.record(source_id=8)

        self.assertEqual(len(self.state.wave_wind_history), 1)
        self.assertEqual(
            self.state.wave_wind_history[0]["label"],
            "Wave reference",
        )

    def test_same_ridge_keeps_the_window(self):
        self.record(source_id=7)
        self.record(source_id=7, speed=10.5)

        self.assertEqual(len(self.state.wave_wind_history), 2)

    def test_falling_back_to_the_proxy_restarts_the_window(self):
        self.record(source_id=7)
        self.record()

        self.assertEqual(len(self.state.wave_wind_history), 1)
        self.assertEqual(
            self.state.wave_wind_history[0]["label"],
            "Ridge proxy",
        )

    def test_moving_the_ridge_restarts_the_window(self):
        sample = wave_sample(source_id=7)
        sample["reference_longitude"] = 11.0
        self.state.vertical_wind_samples = [sample]
        self.state.record_wave_wind_sample(1.0, 47.0, 11.0)

        sample = wave_sample(source_id=7)
        sample["reference_longitude"] = 11.2
        self.state.vertical_wind_samples = [sample]
        self.state.record_wave_wind_sample(1.0, 47.0, 11.0)

        self.assertEqual(len(self.state.wave_wind_history), 1)


class TestWeatherFailureGrace(unittest.TestCase):
    def setUp(self):
        self.state = WeatherState()
        self.state.available = True
        self.state.wave_wind_history = [
            {
                "age_seconds": 0.0,
                "wind_direction_degrees": 270.0,
                "wind_speed_mps": 10.0,
                "label": "Ridge proxy",
            }
        ]
        self.state.update_precipitation_on_aircraft_ratio = lambda: None
        self.state.update_local_time = lambda: None
        self.state.update_solar_position = lambda latitude, longitude: None
        self.state.get_weather_at_location = (
            lambda latitude, longitude, altitude, label: None
        )

    def read(self, elapsed=1.0):
        self.state.read_weather(47.0, 11.0, 2500.0, 1500.0, elapsed)

    def test_one_missed_query_keeps_last_report_and_history(self):
        self.read()

        self.assertTrue(self.state.available)
        self.assertEqual(len(self.state.wave_wind_history), 1)

    def test_sustained_failure_eventually_clears(self):
        self.read()
        self.read()
        self.assertTrue(self.state.available)

        self.read()

        self.assertFalse(self.state.available)
        self.assertEqual(self.state.wave_wind_history, [])


if __name__ == "__main__":
    unittest.main()
