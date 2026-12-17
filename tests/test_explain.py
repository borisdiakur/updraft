import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from updraft.explain import (
    EXPLAIN_STATE_CONFIRM_SECONDS,
    explain_thermals,
    explain_waves,
)
from updraft.settings import Settings


def thermal(**overrides):
    item = {
        "status": "Eligible",
        "distance_m": 0.0,
        "core_radius_m": 100.0,
        "sink_ring_inner_radius_m": 150.0,
        "sink_ring_outer_radius_m": 200.0,
        "lifecycle_phase": "Mature",
        "lifecycle_factor": 1.0,
        "environment_factor": 1.0,
        "in_cloud_lift_factor": 1.0,
        "placement_quality": 1.0,
        "thermal_height_agl_m": 500.0,
        "max_height_agl_m": 2000.0,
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


def band(kind, center_east_m=0.0, center_north_m=0.0, strength=1.0):
    return {
        "kind": kind,
        "strength": strength,
        "center_relative_east_m": center_east_m,
        "center_relative_north_m": center_north_m,
        "bearing_degrees": 0.0,
        "half_length_m": 2000.0,
        "half_width_m": 1100.0,
    }


def waves(
    sources,
    wind_speed=12.0,
    eligible=True,
    message="steady",
    force_backend=None,
    wave_bands=(),
    rotor_zones=(),
    altitude_factor=1.0,
    settings=None,
):
    return explain_waves(
        settings or Settings(),
        types.SimpleNamespace(
            regional_sources=sources,
            regional_keys=[],
            regional_cells={},
            environment_eligible=eligible,
            environment_message=message,
            wind_to_bearing_degrees=90.0,
            wind_speed_mps=wind_speed,
            altitude_factor=altitude_factor,
            wave_bands=list(wave_bands),
            rotor_zones=list(rotor_zones),
            band_spacing_m=2500.0,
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
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0][0], "ok")
        self.assertIn("In thermal lift", lines[0][1])

    def test_cloud_without_a_drawn_thermal_is_not_reported(self):
        lines = thermals(
            [thermal(environment_factor=0.01)],
            cloud=(True, "Working cumulus."),
        )
        self.assertNotIn(
            "Working cloud overhead: thermal below it.",
            [text for _, text in lines],
        )

    def test_faded_top_does_not_claim_full_strength(self):
        # At 1980 m of 2000 m the vertical fade drops the core below
        # the heat-map cutoff, so the normal map draws no thermal and
        # there is no faded top to describe (dev mode, tested below,
        # draws the candidate circle and does describe it).
        lines = thermals(
            [
                thermal(
                    thermal_height_agl_m=1980.0,
                    max_height_agl_m=2000.0,
                    environment_factor=0.4,
                )
            ]
        )
        texts = [text for _, text in lines]
        self.assertFalse(any("full strength" in text for text in texts))
        self.assertFalse(any("Near the top" in text for text in texts))
        self.assertEqual(lines, [("info", "No thermal nearby.")])

    def test_nearest_visible_thermal_gives_distance_and_direction(self):
        lines = thermals(
            [
                thermal(
                    distance_m=1200.0,
                    relative_east_m=850.0,
                    relative_north_m=850.0,
                )
            ]
        )
        self.assertIn(
            "Nearest thermal is 1200 m away to the NE.", lines[0][1]
        )

    def test_distant_thermal_is_not_described(self):
        distant = thermal(
            distance_m=9000.0,
            relative_east_m=9000.0,
            relative_north_m=0.0,
        )
        lines = thermals([distant])
        texts = [text for _, text in lines]
        self.assertIn("No thermal nearby.", texts)
        self.assertFalse(any("Nearest thermal" in text for text in texts))

        settings = Settings()
        settings.dev_mode = True
        lines = thermals([distant], settings=settings)
        self.assertFalse(
            any("Nearest thermal" in text for _, text in lines)
        )

    def test_no_drawn_thermal_is_not_reported_as_lift(self):
        # environment_factor 0.01 keeps the core below the heat-map
        # cutoff: no thermal is drawn, so none is described either.
        lines = thermals([thermal(environment_factor=0.01)])
        texts = [text for _, text in lines]
        self.assertFalse(any("In thermal lift" in text for text in texts))
        self.assertEqual(lines, [("info", "No thermal nearby.")])

    def test_dev_mode_describes_a_faded_candidate_circle(self):
        settings = Settings()
        settings.dev_mode = True
        lines = thermals(
            [thermal(thermal_height_agl_m=1980.0, max_height_agl_m=2000.0)],
            settings=settings,
        )
        self.assertEqual(lines[0][0], "warn")
        self.assertIn("Near the top", lines[0][1])

    def test_dormant_thermal_is_not_described_in_normal_mode(self):
        # A dormant thermal lifts nothing and colours no heat-map cell,
        # so in the normal map there is no thermal to describe.
        lines = thermals(
            [thermal(lifecycle_phase="Dormant", lifecycle_factor=0.0)]
        )
        texts = [text for _, text in lines]
        self.assertFalse(any("resting" in text for text in texts))
        self.assertEqual(lines, [("info", "No thermal nearby.")])

    def test_dormant_thermal_is_described_in_dev_mode(self):
        # Developer mode draws the candidate circle even while the
        # thermal rests, so the resting state is worth explaining.
        settings = Settings()
        settings.dev_mode = True
        lines = thermals(
            [thermal(lifecycle_phase="Dormant", lifecycle_factor=0.0)],
            settings=settings,
        )
        self.assertIn(
            ("bad", "This thermal is resting: no lift right now."), lines
        )

    def test_dormant_thermal_does_not_hide_a_drawn_thermal(self):
        lines = thermals(
            [
                thermal(lifecycle_phase="Dormant", lifecycle_factor=0.0),
                thermal(
                    distance_m=1200.0,
                    relative_east_m=850.0,
                    relative_north_m=850.0,
                ),
            ]
        )
        texts = [text for _, text in lines]
        self.assertFalse(any("resting" in text for text in texts))
        self.assertIn("Nearest thermal is 1200 m away to the NE.", texts[0])

    def test_undrawn_weak_thermals_are_not_described_in_normal_mode(self):
        # Every weak-core reason shares the dormant one's leak: the
        # core is inside its core radius but its base strength is
        # below the heat-map cutoff, so the normal map draws nothing.
        cases = [
            thermal(lifecycle_phase="Decaying", lifecycle_factor=0.02),
            thermal(lifecycle_phase="Growing", lifecycle_factor=0.02),
            thermal(fade_factor=0.02),
        ]
        for candidate in cases:
            with self.subTest(candidate=candidate):
                lines = thermals([candidate])
                self.assertEqual(lines, [("info", "No thermal nearby.")])

    def test_dev_mode_describes_undrawn_weak_thermals(self):
        # Developer mode draws the candidate circle at any strength,
        # so the same weak cores are explained there.
        settings = Settings()
        settings.dev_mode = True
        cases = [
            (
                thermal(lifecycle_phase="Decaying", lifecycle_factor=0.02),
                "almost died out",
            ),
            (
                thermal(lifecycle_phase="Growing", lifecycle_factor=0.02),
                "still too weak",
            ),
            (
                thermal(environment_factor=0.01),
                "too weak to show here",
            ),
            (
                thermal(fade_factor=0.02),
                "below the map's display threshold",
            ),
        ]
        for candidate, expected in cases:
            with self.subTest(expected=expected):
                lines = thermals([candidate], settings=settings)
                self.assertIn(expected, lines[0][1])

    def test_drawn_thermal_at_core_edge_is_still_described(self):
        # Base strength is above the cutoff (the core centre colours
        # cells) but the edge fade leaves no lift at the glider, 99 m
        # into a 100 m core faded from halfway: the drawn thermal is
        # still explained in normal mode.
        lines = thermals(
            [
                thermal(
                    distance_m=99.0,
                    edge_fade_fraction=0.5,
                    thermal_height_agl_m=1800.0,
                )
            ]
        )
        self.assertIn("Near the top", lines[0][1])

        lines = thermals(
            [thermal(distance_m=99.0, edge_fade_fraction=0.5)]
        )
        self.assertIn("fading edge", lines[0][1])

    def test_undrawn_thermal_does_not_hide_a_drawn_thermal(self):
        lines = thermals(
            [
                thermal(thermal_height_agl_m=1980.0),
                thermal(
                    distance_m=1200.0,
                    relative_east_m=850.0,
                    relative_north_m=850.0,
                ),
            ]
        )
        texts = [text for _, text in lines]
        self.assertFalse(any("Near the top" in text for text in texts))
        self.assertIn("Nearest thermal is 1200 m away to the NE.", texts[0])

    def test_zero_thermal_strength_draws_no_thermal(self):
        # A zero strength setting colours no cell (the heat map's
        # reference strength floors at 0.5 m/s), so no lift is claimed.
        settings = Settings()
        settings.thermal_strength_mps = 0.0
        lines = thermals([thermal()], settings=settings)
        self.assertEqual(lines, [("info", "No thermal nearby.")])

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
        self.assertNotIn("between", self.position("None")[1])

    def test_drawn_wave_band_wins_over_a_wind_rejection(self):
        lines = waves(
            [self.source(wind_eligible=False, crosswind_angle_degrees=20.0)],
            wave_bands=[band("Lift")],
        )
        self.assertEqual(lines[0][0], "ok")
        self.assertIn("In wave lift", lines[0][1])

    def test_drawn_wave_band_with_closed_gate_is_not_called_no_wave(self):
        lines = waves(
            [self.source()],
            eligible=False,
            message="convective climb 3.0 m/s; wave gate closed",
            wave_bands=[band("Lift")],
        )
        self.assertEqual(lines[0][0], "warn")
        self.assertIn("gate is closed", lines[0][1])
        self.assertNotIn("No wave", lines[0][1])

    def test_distant_wave_beyond_map_is_still_reported(self):
        # Beyond the 4 km map range the wave is not drawn, but its
        # lenticular cloud is visible in the sim: report the lift's
        # distance instead of denying any wave nearby.
        lines = waves(
            [self.source()],
            wave_bands=[
                band("Lift", center_east_m=10000.0),
                band("Sink", center_east_m=12500.0),
            ],
        )
        self.assertIn(
            "nearest wave lift is 8900 m away to the E.", lines[0][1]
        )
        self.assertNotIn("between", lines[0][1])

    def test_wave_beyond_reporting_range_is_not_described(self):
        lines = waves(
            [self.source()],
            wave_bands=[band("Lift", center_east_m=25000.0)],
        )
        self.assertIn("No wave nearby.", lines[0][1])
        self.assertNotIn("away", lines[0][1])

    def test_nearest_visible_wave_gives_distance_and_direction(self):
        lines = waves(
            [self.source()],
            wave_bands=[
                band("Lift", center_east_m=2000.0, center_north_m=2000.0)
            ],
        )
        self.assertIn(
            "nearest wave lift is 900 m away to the NE.", lines[0][1]
        )

    def test_nearest_wave_is_a_band_not_a_rotor(self):
        # The rotor sits between bands and its edge is nearer, but
        # the next *wave* is the lift band beyond it.
        lines = waves(
            [self.source()],
            wave_bands=[
                band("Lift", center_east_m=2000.0, center_north_m=2000.0)
            ],
            rotor_zones=[band("Rotor", center_east_m=800.0)],
        )

        self.assertIn(
            "nearest wave lift is 900 m away to the NE.", lines[0][1]
        )
        self.assertNotIn("rotor", lines[0][1])

    def test_nearest_wave_reported_is_lift_not_sink(self):
        # The sink band's edge is nearer than the lift band's, but
        # outside the wave the pilot is looking for lift.
        lines = waves(
            [self.source()],
            wave_bands=[
                band("Sink", center_east_m=2000.0),
                band("Lift", center_east_m=3500.0),
            ],
        )

        self.assertIn(
            "nearest wave lift is 2400 m away to the E.", lines[0][1]
        )
        self.assertNotIn("sink", lines[0][1])

    def test_sink_only_nearby_reports_no_lift(self):
        lines = waves(
            [self.source()],
            wave_bands=[band("Sink", center_east_m=2000.0)],
        )

        self.assertIn("No wave lift nearby.", lines[0][1])
        self.assertNotIn("nearest wave sink", lines[0][1])

    def test_no_wave_reason_does_not_hop_between_reasons(self):
        # The displayed reason only changes once a different reason
        # has persisted for the confirm window; until then the
        # established reason is held.
        wmap = types.SimpleNamespace(
            regional_sources=[],
            regional_keys=[],
            regional_cells={},
            environment_eligible=True,
            environment_message="steady",
            wind_to_bearing_degrees=90.0,
            wind_speed_mps=12.0,
            altitude_factor=1.0,
            wave_bands=[],
            rotor_zones=[],
            band_spacing_m=2500.0,
        )
        settings = Settings()

        lines = explain_waves(settings, wmap)
        self.assertIn("No ridge nearby", lines[0][1])

        # A wind reason appears (source present, wind ineligible)...
        wmap.regional_sources = [
            self.source(
                wind_eligible=False, crosswind_angle_degrees=20.0
            )
        ]
        lines = explain_waves(settings, wmap)
        self.assertIn("No ridge nearby", lines[0][1])

        # ...and replaces the held reason only after persisting.
        wmap._explain_pending_since -= (
            EXPLAIN_STATE_CONFIRM_SECONDS + 1.0
        )
        lines = explain_waves(settings, wmap)
        self.assertIn("does not cross the ridge", lines[0][1])

    def test_early_candidate_is_not_called_a_forming_wave(self):
        # A fresh candidate is a hypothesis, not a forming wave: it
        # may never promote, so the explainer must not promise one.
        lines = waves(
            [
                self.source(
                    state="candidate",
                    confidence=0.1,
                    candidate_age_seconds=1.0,
                    east_m=1000.0,
                    north_m=0.0,
                )
            ]
        )

        self.assertIn("No wave nearby.", [text for _, text in lines])
        self.assertNotIn("forming", lines[0][1])

    def test_imminent_candidate_is_called_forming(self):
        lines = waves(
            [
                self.source(
                    state="candidate",
                    confidence=0.9,
                    candidate_age_seconds=10.0,
                    east_m=1000.0,
                    north_m=0.0,
                )
            ]
        )

        self.assertIn(
            "No wave is shown yet: a wave is forming nearby.",
            lines[0][1],
        )

    def test_rendering_in_bands_do_not_contradict_forming(self):
        # Bands exist but are below the heat visibility threshold
        # (rendering in after promotion): forming, not "no wave".
        lines = waves(
            [
                self.source(
                    state="active",
                    strength=0.5,
                    render_strength=0.05,
                    east_m=1000.0,
                    north_m=0.0,
                )
            ],
            wave_bands=[band("Lift", center_east_m=3000.0, strength=0.01)],
        )

        self.assertIn("forming nearby", lines[0][1])

    def test_far_rendering_wave_is_still_called_forming(self):
        # Crest beyond map range but its rendering-in bands are not
        # visible yet: forming, not a denial (the lenticular cloud
        # is already visible in the sim ahead).
        lines = waves(
            [
                self.source(
                    state="active",
                    strength=0.5,
                    render_strength=0.05,
                    east_m=11600.0,
                    north_m=0.0,
                )
            ],
            wave_bands=[band("Lift", center_east_m=12000.0, strength=0.01)],
        )

        self.assertIn("forming nearby", lines[0][1])

    def test_far_active_source_is_not_called_nearby(self):
        lines = waves(
            [self.source(state="active", east_m=20000.0, north_m=0.0)]
        )

        self.assertIn("No wave nearby.", [text for _, text in lines])
        self.assertNotIn("active nearby", lines[0][1])

    def test_gap_between_drawn_bands_is_between_zones(self):
        lines = waves(
            [self.source()],
            wave_bands=[
                band("Lift", center_east_m=-1250.0),
                band("Sink", center_east_m=1250.0),
            ],
        )
        self.assertIn("between", lines[0][1])

    def test_invisible_wave_is_not_described_in_normal_mode(self):
        # Peak heat value 4.0 * 0.05 * 0.2 = 0.04 m/s is below the heat
        # map's display cutoff (0.04 * thermal strength 2.0 = 0.08 m/s):
        # nothing is drawn, so nothing may be explained as visible.
        lines = waves(
            [self.source()],
            wave_bands=[
                band("Lift", center_east_m=-1250.0, strength=0.05),
                band("Sink", center_east_m=1250.0, strength=0.05),
            ],
            altitude_factor=0.2,
        )
        texts = [text for _, text in lines]
        self.assertNotIn("between", texts[0])
        self.assertIn("No wave nearby.", texts)

        backend = types.SimpleNamespace(
            wave_active_zone_kind="Lift",
            wave_active_strength_mps=0.03,
            rotor_active=False,
        )
        lines = waves(
            [self.source()],
            wave_bands=[band("Lift", strength=0.05)],
            altitude_factor=0.2,
            force_backend=backend,
        )
        self.assertNotIn("In wave lift", [text for _, text in lines][0])

    def test_dev_mode_describes_the_dim_wave_outline(self):
        # Developer mode draws the outlines at any strength, so the
        # between-zones explanation is describing something visible.
        settings = Settings()
        settings.dev_mode = True
        lines = waves(
            [self.source()],
            wave_bands=[
                band("Lift", center_east_m=-1250.0, strength=0.05),
                band("Sink", center_east_m=1250.0, strength=0.05),
            ],
            altitude_factor=0.2,
            settings=settings,
        )
        self.assertIn("between", lines[0][1])

    def test_wrong_wind_angle(self):
        lines = waves([self.source(wind_eligible=False, crosswind_angle_degrees=20.0)])
        self.assertIn("angle", lines[0][1])

    def test_unsteady_wind(self):
        lines = waves(
            [self.source()],
            eligible=False,
            message="wind direction spread 30 deg; limit 20 deg",
        )
        self.assertIn("30 deg", lines[0][1])
        self.assertIn("20 deg", lines[0][1])
        self.assertIn("30 s", lines[0][1])
        self.assertNotIn("gusty", lines[0][1].lower())

    def test_gusty_wind_reports_the_measured_spread(self):
        lines = waves(
            [self.source()],
            eligible=False,
            message="wind speed spread 5.6 m/s; limit 4.0 m/s",
        )
        self.assertIn("5.6 m/s", lines[0][1])
        self.assertIn("4.0 m/s", lines[0][1])
        self.assertIn("30 s", lines[0][1])
        self.assertNotIn("gusty", lines[0][1].lower())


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
