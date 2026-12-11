import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from updraft.explain import explain_thermals, explain_waves
from updraft.settings import Settings


def thermal(**overrides):
    item = {
        "status": "Eligible",
        "distance_m": 0.0,
        "core_radius_m": 100.0,
        "sink_ring_outer_radius_m": 200.0,
        "lifecycle_phase": "Mature",
        "lifecycle_factor": 1.0,
        "environment_factor": 1.0,
    }
    item.update(overrides)
    return item


def thermals(candidates, cloud=None, settings=None, agl_m=800.0):
    map_ = types.SimpleNamespace(
        candidates=candidates,
        assess_overhead_cloud=lambda *args: cloud,
    )
    aircraft = types.SimpleNamespace(agl_m=agl_m, paused=False, replay=False)
    return explain_thermals(
        settings or Settings(), aircraft, map_, None, None
    )


def waves(
    sources,
    wind_speed=12.0,
    eligible=True,
    message="steady",
    force_backend=None,
):
    return explain_waves(
        Settings(),
        types.SimpleNamespace(
            regional_sources=sources,
            regional_keys=[],
            regional_cells={},
            environment_eligible=eligible,
            environment_message=message,
            wind_to_bearing_degrees=90.0,
            wind_speed_mps=wind_speed,
            altitude_factor=1.0,
        ),
        force_backend,
    )


class TestExplainThermals(unittest.TestCase):
    def test_dying_thermal(self):
        lines = thermals(
            [thermal(lifecycle_phase="Decaying", lifecycle_factor=0.2)]
        )
        self.assertEqual(lines[0][0], "warn")
        self.assertIn("dying out", lines[0][1])

    def test_cloud_without_thermal_gives_its_reason(self):
        lines = thermals(
            [thermal(distance_m=900.0)], cloud=(False, "Cloud is flat.")
        )
        self.assertIn(("bad", "No thermal under this cloud. Cloud is flat."), lines)

    def test_cloud_reason_hidden_while_in_a_thermal(self):
        lines = thermals([thermal()], cloud=(False, "It is raining."))
        self.assertEqual(lines, [("ok", "You are in a thermal at full strength.")])

    def test_rejection_is_translated(self):
        lines = thermals([thermal(status="Rejected: precipitation")])
        self.assertEqual(lines, [("bad", "Rain: no thermals form under precipitation.")])

    def test_too_low(self):
        lines = thermals([thermal()], agl_m=10.0)
        self.assertEqual(lines[0][0], "bad")

    def test_far_thermal_is_only_a_note(self):
        lines = thermals([thermal(distance_m=900.0)])
        self.assertEqual(lines[0][0], "info")


class TestExplainWaves(unittest.TestCase):
    def source(self, **overrides):
        item = {
            "strength": 0.5,
            "state": "active",
            "wind_eligible": True,
            "crosswind_angle_degrees": 80.0,
        }
        item.update(overrides)
        return item

    def test_active_wave_without_backend_state_is_neutral(self):
        self.assertEqual(waves([self.source()])[0][0], "info")

    def position(self, kind, strength=0.0, rotor_active=False):
        backend = types.SimpleNamespace(
            wave_active_zone_kind=kind,
            wave_active_strength_mps=strength,
            rotor_active=rotor_active,
        )
        return waves([self.source()], force_backend=backend)[0]

    def test_says_where_the_glider_is_in_the_wave(self):
        level, text = self.position("Lift", 2.5)
        self.assertEqual((level, text[:12]), ("ok", "In wave lift"))
        level, text = self.position("Sink", -2.5)
        self.assertEqual((level, text[:12]), ("bad", "In wave sink"))
        level, text = self.position("Rotor", -0.5)
        self.assertEqual((level, text[:8]), ("warn", "In rotor"))
        self.assertEqual(self.position("None", rotor_active=True)[1][:8], "In rotor")
        self.assertIn("between", self.position("None")[1])

    def test_wrong_wind_angle(self):
        lines = waves([self.source(wind_eligible=False, crosswind_angle_degrees=20.0)])
        self.assertIn("angle", lines[0][1])

    def test_unsteady_wind(self):
        lines = waves(
            [self.source()],
            eligible=False,
            message="wind direction spread 30 deg; limit 20 deg",
        )
        self.assertIn("direction", lines[0][1])


class TestDevFlag(unittest.TestCase):
    def test_default_off_and_reset_keeps_it(self):
        settings = Settings()
        self.assertFalse(settings.dev_mode)
        settings.dev_mode = True
        settings.reset_to_defaults()
        self.assertTrue(settings.dev_mode)

    def test_only_true_enables_it(self):
        settings = Settings()
        settings.dev_mode = "yes"
        settings.validate()
        self.assertFalse(settings.dev_mode)
