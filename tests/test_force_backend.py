import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

if "XPPython3" not in sys.modules:
    _xp_pkg = types.ModuleType("XPPython3")
    _xp_pkg.xp = mock.MagicMock()
    _xp_pkg.xp_imgui = mock.MagicMock()
    sys.modules["XPPython3"] = _xp_pkg

from updraft.force_backend import ForceBackend
from updraft.settings import Settings


class FakeXP:
    def __init__(self):
        self.values = {
            "sim/flightmodel/forces/fnrml_plug_acf": 0.0,
            "sim/flightmodel/forces/faxil_plug_acf": 0.0,
            "sim/flightmodel/forces/L_plug_acf": 0.0,
        }

    def findDataRef(self, path):
        return path if path in self.values else None

    def getDataf(self, ref):
        return self.values[ref]

    def setDataf(self, ref, value):
        self.values[ref] = value


def make_aircraft(**overrides):
    ac = types.SimpleNamespace(
        paused=False,
        replay=False,
        agl_m=500.0,
        vertical_speed_fpm=0.0,
        roll_degrees=0.0,
        true_heading_degrees=0.0,
        true_airspeed_mps=25.0,
        mass_kg=500.0,
    )
    for k, v in overrides.items():
        setattr(ac, k, v)
    return ac


def make_candidate(**overrides):
    cand = {
        "key": "c1",
        "status": "Eligible",
        "thermal_height_agl_m": 500.0,
        "max_height_agl_m": 2000.0,
        "lifecycle_factor": 1.0,
        "in_cloud_lift_factor": 1.0,
        "environment_factor": 1.0,
        "placement_quality": 1.0,
        "distance_m": 0.0,
        "relative_east_m": 0.0,
        "relative_north_m": 0.0,
        "core_radius_m": 250.0,
        "sink_ring_inner_radius_m": 320.0,
        "sink_ring_outer_radius_m": 550.0,
    }
    cand.update(overrides)
    return cand


def make_rotor_wave_map(**zone_overrides):
    zone = {
        "kind": "Rotor",
        "strength": 1.0,
        "center_relative_east_m": 0.0,
        "center_relative_north_m": 0.0,
        "bearing_degrees": 0.0,
        "wind_east": 1.0,
        "wind_north": 0.0,
        "half_length_m": 3000.0,
        "half_width_m": 600.0,
    }
    zone.update(zone_overrides)
    return types.SimpleNamespace(
        environment_eligible=True,
        altitude_factor=1.0,
        wave_bands=[],
        rotor_zones=[zone],
    )


class TestRotor(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch("updraft.force_backend.xp", FakeXP())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.backend = ForceBackend()
        self.backend.find_datarefs()
        # Deterministic gusts: unseeded, ~7 gust segments in 5 s can
        # all land on one side (or too small), flaking the excursion
        # assertions in the turbulence test. Seed 206 is picked for
        # its margin (~720 N both ways vs. the 100 N asserted); if
        # the gust call sequence ever changes, this test will fail
        # every run rather than intermittently, and the seed should
        # be re-picked. Production keeps the unseeded RNG.
        self.backend.rng.seed(206)
        self.settings = Settings()
        self.tmap = types.SimpleNamespace(candidates=[])

    def run_rotor(self, wmap, seconds=3.0):
        forces = []
        for _ in range(int(seconds / 0.05)):
            self.backend.update(make_aircraft(), self.tmap, wmap, self.settings, 0.05)
            forces.append(self.backend.last_rotor_normal_force_n)
        return forces

    def test_upwind_side_lifts_and_downwind_side_sinks(self):
        # Glider at origin; zone centre east (downwind) of it = glider upwind.
        self.settings.wave_rotor_turbulence = 0.0
        self.run_rotor(make_rotor_wave_map(center_relative_east_m=300.0), 5.0)
        self.assertEqual(self.backend.wave_active_zone_kind, "Rotor")
        self.assertGreater(self.backend.wave_active_strength_mps, 0.0)

        self.run_rotor(make_rotor_wave_map(center_relative_east_m=-300.0), 5.0)
        self.assertLess(self.backend.wave_active_strength_mps, 0.0)

    def test_shaped_rotor_profile_is_centreline_relative(self):
        # Glider on the bend of the shaped centreline: inside the rotor
        # (factor > 0) but at its middle, so the profile is zero rather
        # than the saturated downwind value the straight axis would give.
        shape = ((-1500.0, 0.0, 1.0), (0.0, 1000.0, 1.0), (1500.0, 0.0, 1.0))
        wmap = make_rotor_wave_map(
            center_relative_east_m=-1000.0, shape=shape
        )

        rotor = self.backend.rotor_state(
            make_aircraft(), wmap, self.settings
        )

        self.assertIsNotNone(rotor)
        self.assertGreater(rotor["factor"], 0.0)
        self.assertAlmostEqual(rotor["profile"], 0.0)

    def test_turbulence_is_irregular_and_off_outside_the_rotor(self):
        wmap = make_rotor_wave_map()
        forces = self.run_rotor(wmap, 5.0)
        self.assertTrue(self.backend.rotor_active)
        self.assertGreater(max(forces), 100.0)
        self.assertLess(min(forces), -100.0)

        far = make_rotor_wave_map(center_relative_east_m=20000.0)
        self.run_rotor(far, 5.0)
        self.assertFalse(self.backend.rotor_active)
        self.assertEqual(self.backend.last_rotor_normal_force_n, 0.0)

    def test_turbulence_setting_zero_gives_no_jolts(self):
        self.settings.wave_rotor_turbulence = 0.0
        forces = self.run_rotor(make_rotor_wave_map(), 3.0)
        self.assertEqual(max(abs(f) for f in forces), 0.0)


class TestForceBackend(unittest.TestCase):
    def setUp(self):
        self.fake_xp = FakeXP()
        self.patcher = mock.patch("updraft.force_backend.xp", self.fake_xp)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

        self.backend = ForceBackend()
        self.backend.find_datarefs()
        self.settings = Settings()

    def test_safety_gates_suspend_forces(self):
        tmap = types.SimpleNamespace(candidates=[make_candidate()])
        wmap = types.SimpleNamespace(environment_eligible=False, wave_bands=[], rotor_zones=[])

        for ac_overrides, setting_overrides in (
            ({"paused": True}, {}),
            ({"replay": True}, {}),
            ({"agl_m": 20.0}, {}),
            ({}, {"master_enabled": False}),
        ):
            settings = Settings()
            for k, v in setting_overrides.items():
                setattr(settings, k, v)
            self.backend.last_normal_force_n = 500.0
            self.backend.update(make_aircraft(**ac_overrides), tmap, wmap, settings, 0.05)
            self.assertEqual(self.backend.last_normal_force_n, 0.0)
            self.assertEqual(self.backend.active_effect, "None")

    def test_thermal_core_applies_lift_axial_force_and_climb_limiter(self):
        tmap = types.SimpleNamespace(candidates=[make_candidate()])
        wmap = types.SimpleNamespace(
            environment_eligible=False,
            environment_message="gate closed",
            wave_bands=[],
            rotor_zones=[],
        )

        self.backend.update(make_aircraft(vertical_speed_fpm=0.0), tmap, wmap, self.settings, 0.1)
        self.assertEqual(self.backend.active_effect, "Core")
        self.assertGreater(self.backend.last_normal_force_n, 0.0)
        self.assertLess(self.backend.last_axial_force_n, 0.0)
        self.assertEqual(self.backend.climb_limit_factor, 1.0)

        # Above climb cutoff, climb limit factor drops to zero
        self.backend.update(
            make_aircraft(vertical_speed_fpm=self.settings.force_climb_limit_fpm + 50.0),
            tmap,
            wmap,
            self.settings,
            0.1,
        )
        self.assertEqual(self.backend.climb_limit_factor, 0.0)

    def test_sink_enclosure_cancels_opposing_rings_but_keeps_flank(self):
        opposing = [
            make_candidate(key="w", distance_m=420.0, relative_east_m=-420.0, relative_north_m=0.0),
            make_candidate(key="e", distance_m=420.0, relative_east_m=420.0, relative_north_m=0.0),
        ]
        effect = self.backend.find_effect(
            make_aircraft(),
            types.SimpleNamespace(candidates=opposing),
            self.settings,
        )
        self.assertIsNotNone(effect)
        self.assertAlmostEqual(effect["strength_mps"], 0.0, places=5)

        flank = [
            make_candidate(key="e1", distance_m=420.0, relative_east_m=420.0, relative_north_m=0.0),
            make_candidate(key="e2", distance_m=430.0, relative_east_m=430.0, relative_north_m=0.0),
        ]
        flank_effect = self.backend.find_effect(
            make_aircraft(),
            types.SimpleNamespace(candidates=flank),
            self.settings,
        )
        self.assertIsNotNone(flank_effect)
        self.assertLess(flank_effect["strength_mps"], -0.1)

    def test_wave_strength_setting_raises_the_normal_force_cap(self):
        self.settings.wave_force_enabled = True
        self.settings.wave_strength_mps = 6.0
        self.settings.wave_force_per_mps_n = 290.0
        self.settings.wave_force_maximum_normal_n = 900.0
        self.settings.wave_force_normal_ramp_n_per_second = 100000.0
        wmap = types.SimpleNamespace(
            environment_eligible=True,
            environment_message="steady",
            altitude_factor=1.0,
            wave_bands=[
                {
                    "kind": "Lift",
                    "strength": 1.0,
                    "center_relative_east_m": 0.0,
                    "center_relative_north_m": 0.0,
                    "bearing_degrees": 0.0,
                    "half_length_m": 2000.0,
                    "half_width_m": 1000.0,
                }
            ],
            rotor_zones=[],
        )

        for _ in range(5):
            self.backend.update(
                make_aircraft(agl_m=400.0),
                types.SimpleNamespace(candidates=[]),
                wmap,
                self.settings,
                0.1,
            )

        self.assertAlmostEqual(self.backend.last_wave_normal_force_n, 6.0 * 290.0)

    def test_closed_environment_gate_does_not_yank_wave_force(self):
        # The environment verdict is folded into the bands' render
        # fade by WaveMap; the force backend must not zero the force
        # at a separate fast rate while those bands still carry lift.
        # (The old gate-close ramp zeroed ~1160 N in a fraction of a
        # second: rocket lift to sink in one step.)
        self.settings.wave_force_enabled = True
        self.settings.wave_force_normal_ramp_n_per_second = 100.0
        wmap = types.SimpleNamespace(
            environment_eligible=False,
            environment_message="gate closed",
            altitude_factor=1.0,
            wave_bands=[
                {
                    "kind": "Lift",
                    "strength": 1.0,
                    "center_relative_east_m": 0.0,
                    "center_relative_north_m": 0.0,
                    "bearing_degrees": 0.0,
                    "half_length_m": 2000.0,
                    "half_width_m": 1000.0,
                }
            ],
            rotor_zones=[],
        )
        target_n = (
            self.settings.wave_strength_mps
            * self.settings.wave_force_per_mps_n
        )
        self.backend.last_wave_normal_force_n = target_n

        for _ in range(20):
            self.backend.update(
                make_aircraft(agl_m=400.0),
                types.SimpleNamespace(candidates=[]),
                wmap,
                self.settings,
                0.05,
            )

        self.assertFalse(self.backend.wave_gate_open)
        self.assertEqual(self.backend.wave_active_zone_kind, "Lift")
        self.assertGreater(self.backend.last_wave_normal_force_n, target_n * 0.9)

    def test_missing_wave_map_ramps_wave_force_to_zero(self):
        self.settings.wave_force_enabled = True
        self.backend.last_wave_normal_force_n = 500.0

        message = self.backend.update_wave(
            make_aircraft(agl_m=400.0), None, self.settings, 0.05
        )

        self.assertIn("unavailable", message)
        self.assertLess(self.backend.last_wave_normal_force_n, 500.0)
        self.assertEqual(self.backend.wave_active_zone_kind, "None")

    def test_path_force_scales_inversely_with_airspeed(self):
        slow = self.backend.path_force_for_climb(2.0, make_aircraft(true_airspeed_mps=20.0), 1500.0)
        fast = self.backend.path_force_for_climb(2.0, make_aircraft(true_airspeed_mps=40.0), 1500.0)
        self.assertLess(slow, 0.0)
        self.assertAlmostEqual(slow, 2.0 * fast, places=3)

    def test_roll_calibration_pulse_and_wave_force(self):
        ac = make_aircraft(agl_m=400.0)
        self.backend.start_roll_calibration_pulse(ac, self.settings)
        self.assertGreater(self.backend.roll_calibration_remaining_seconds, 0.0)

        tmap = types.SimpleNamespace(candidates=[])
        wmap = types.SimpleNamespace(
            environment_eligible=True,
            environment_message="steady",
            altitude_factor=1.0,
            wave_bands=[
                {
                    "kind": "Lift",
                    "strength": 1.0,
                    "center_relative_east_m": 0.0,
                    "center_relative_north_m": 0.0,
                    "bearing_degrees": 0.0,
                    "half_length_m": 2000.0,
                    "half_width_m": 1000.0,
                }
            ],
            rotor_zones=[],
        )
        self.backend.update(ac, tmap, wmap, self.settings, 0.05)
        self.assertEqual(self.backend.active_effect, "Roll calibration")
        self.assertEqual(
            self.fake_xp.values["sim/flightmodel/forces/L_plug_acf"],
            self.settings.force_roll_calibration_moment_nm,
        )

        # After pulse expires, wave force engages when enabled
        self.settings.wave_force_enabled = True
        self.backend.roll_calibration_remaining_seconds = 0.0
        self.backend.update(ac, tmap, wmap, self.settings, 0.1)
        self.assertEqual(self.backend.wave_active_zone_kind, "Lift")
        self.assertGreater(self.backend.last_wave_normal_force_n, 0.0)


class TestWaveZoneProfile(unittest.TestCase):
    def factor(self, along_m, cross_m, half_length_m=2000.0, half_width_m=1000.0):
        zone = {
            "center_relative_east_m": -cross_m,
            "center_relative_north_m": -along_m,
            "bearing_degrees": 0.0,
            "half_length_m": half_length_m,
            "half_width_m": half_width_m,
        }

        return ForceBackend().zone_containment_factor(zone, None)

    def test_core_of_a_zone_has_full_strength(self):
        self.assertAlmostEqual(self.factor(0.0, 0.0), 1.0)
        self.assertAlmostEqual(self.factor(900.0, 0.0), 1.0)  # within 50% along
        self.assertAlmostEqual(self.factor(0.0, 350.0), 1.0)  # within 40% across

    def test_strength_fades_to_zero_at_the_edges(self):
        self.assertLess(self.factor(1500.0, 0.0), 1.0)
        self.assertGreater(self.factor(1500.0, 0.0), 0.0)
        self.assertLess(self.factor(0.0, 700.0), 1.0)
        self.assertGreater(self.factor(0.0, 700.0), 0.0)
        self.assertEqual(self.factor(2000.0, 0.0), 0.0)
        self.assertEqual(self.factor(0.0, 1000.0), 0.0)

    def test_average_strength_inside_a_zone_is_well_above_a_third(self):
        samples = [
            self.factor(along, cross)
            for along in range(-1900, 2000, 100)
            for cross in range(-950, 1000, 50)
        ]

        self.assertGreater(sum(samples) / len(samples), 0.5)


if __name__ == "__main__":
    unittest.main()
