import math
import random

from XPPython3 import xp

from .constants import (
    STANDARD_GRAVITY_MPS2,
    THERMAL_FORCE_FALLBACK_MASS_KG,
    THERMAL_FORCE_MINIMUM_AIRSPEED_MPS,
    WAVE_ROTOR_FULL_AGL_M,
    WAVE_ROTOR_GUST_PEAK_MPS,
    WAVE_ROTOR_TOP_AGL_M,
)
from .lift_map import rotor_across, zone_containment_factor
from .thermal_map import core_lift_factor, thermal_intensity


class GustNoise:
    """Irregular jolts: eases between random targets every 0.25-1.1 s."""

    def __init__(self, rng):
        self.rng = rng
        self.start = 0.0
        self.target = 0.0
        self.value = 0.0
        self.elapsed = 0.0
        self.duration = 0.5

    def step(self, seconds):
        self.elapsed += seconds

        if self.elapsed >= self.duration:
            self.start = self.target
            self.target = self.rng.choice((-1.0, 1.0)) * (
                self.rng.random() ** 0.6
            )
            self.duration = self.rng.uniform(0.25, 1.1)
            self.elapsed = 0.0

        fraction = max(0.0, min(1.0, self.elapsed / self.duration))
        eased = fraction * fraction * (3.0 - 2.0 * fraction)
        self.value = self.start + (self.target - self.start) * eased

        return self.value


class ForceBackend:
    def __init__(self):
        self.rng = random.Random()
        self.gust_vertical = GustNoise(self.rng)
        self.gust_axial = GustNoise(self.rng)
        self.gust_roll = GustNoise(self.rng)
        self.rotor_target = 0.0
        self.rotor_level = 0.0
        self.rotor_active = False
        self.last_rotor_normal_force_n = 0.0
        self.last_rotor_axial_force_n = 0.0
        self.last_rotor_roll_moment_nm = 0.0
        self.normal_force_dataref = None
        self.axial_force_dataref = None
        self.roll_moment_dataref = None
        self.available = False
        self.roll_calibration_remaining_seconds = 0.0
        self.last_normal_force_n = 0.0
        self.last_axial_force_n = 0.0
        self.last_roll_moment_nm = 0.0
        self.last_wave_normal_force_n = 0.0
        self.last_wave_axial_force_n = 0.0
        self.active_candidate_key = None
        self.active_effect = "None"
        self.active_candidate_strength_mps = 0.0
        self.climb_limit_factor = 1.0
        self.wave_active_zone_kind = "None"
        self.wave_active_strength_mps = 0.0
        self.wave_gate_open = False
        self.message = "Force adapter not initialized."

    def find_datarefs(self):
        self.normal_force_dataref = xp.findDataRef(
            "sim/flightmodel/forces/fnrml_plug_acf"
        )
        self.axial_force_dataref = xp.findDataRef(
            "sim/flightmodel/forces/faxil_plug_acf"
        )
        self.roll_moment_dataref = xp.findDataRef(
            "sim/flightmodel/forces/L_plug_acf"
        )
        self.available = all(
            (
                self.normal_force_dataref,
                self.axial_force_dataref,
                self.roll_moment_dataref,
            )
        )
        self.message = (
            "Force adapter ready. Thermal and wave force are off."
            if self.available
            else "Required additive force datarefs were not found."
        )
        print(
            "[Updraft] "
            + (
                "Additive lift, axial-force, and roll-moment datarefs found"
                if self.available
                else "Required additive force datarefs were not found"
            )
        )

    def start_roll_calibration_pulse(self, aircraft_state, settings):
        if not self.available or not settings.master_enabled:
            self.message = (
                "Roll calibration unavailable: force backend or master "
                "enable is off."
            )
        elif (
            aircraft_state.paused
            or aircraft_state.replay
            or aircraft_state.agl_m < 200.0
        ):
            self.message = (
                "Roll calibration requires live flight above 200 m AGL."
            )
        else:
            self.roll_calibration_remaining_seconds = (
                settings.force_roll_calibration_duration_seconds
            )
            self.message = (
                "Roll calibration pulse armed: "
                f"+{settings.force_roll_calibration_moment_nm:.0f} Nm."
            )

    def update(
        self,
        aircraft_state,
        thermal_map,
        wave_map,
        settings,
        elapsed_seconds,
    ):
        elapsed_seconds = max(0.0, min(float(elapsed_seconds), 0.1))

        if (
            not self.available
            or not settings.master_enabled
            or aircraft_state.paused
            or aircraft_state.replay
            or aircraft_state.agl_m < settings.force_minimum_agl_m
        ):
            self.clear_applied_state()
            self.roll_calibration_remaining_seconds = 0.0
            self.climb_limit_factor = 1.0
            self.wave_gate_open = False
            self.message = "Force suspended by a safety gate."
            return

        if self.roll_calibration_remaining_seconds > 0.0:
            self.last_normal_force_n = 0.0
            self.last_axial_force_n = 0.0
            self.last_wave_normal_force_n = 0.0
            self.last_wave_axial_force_n = 0.0
            self.last_rotor_normal_force_n = 0.0
            self.last_rotor_axial_force_n = 0.0
            self.last_rotor_roll_moment_nm = 0.0
            self.last_roll_moment_nm = (
                settings.force_roll_calibration_moment_nm
            )
            self.active_effect = "Roll calibration"
            self.apply_forces()
            self.roll_calibration_remaining_seconds = max(
                0.0,
                self.roll_calibration_remaining_seconds - elapsed_seconds,
            )
            self.message = (
                "Roll calibration pulse active: "
                f"{self.last_roll_moment_nm:+.0f} Nm."
            )
            return

        thermal_message = self.update_thermal(
            aircraft_state,
            thermal_map,
            settings,
            elapsed_seconds,
        )
        wave_message = self.update_wave(
            aircraft_state,
            wave_map,
            settings,
            elapsed_seconds,
        )

        self.update_rotor_turbulence(settings, elapsed_seconds)
        self.apply_forces()
        self.message = f"{thermal_message} | {wave_message}"

    def update_thermal(
        self,
        aircraft_state,
        thermal_map,
        settings,
        elapsed_seconds,
    ):
        if not settings.thermals_enabled:
            self.ramp_thermal_zero(settings, elapsed_seconds)
            self.climb_limit_factor = 1.0
            return "Thermal force is off."

        effect = self.find_effect(aircraft_state, thermal_map, settings)

        if effect is None:
            self.climb_limit_factor = 1.0
            self.ramp_thermal_zero(settings, elapsed_seconds)
            return "No eligible core or sink ring contains the glider."

        strength_mps = effect["strength_mps"]

        if effect["effect"] == "Core" and strength_mps > 0.0:
            self.climb_limit_factor = self.climb_factor(
                aircraft_state.vertical_speed_fpm,
                settings,
            )
            strength_mps *= self.climb_limit_factor
            effect["roll_moment_nm"] *= self.climb_limit_factor
        else:
            self.climb_limit_factor = 1.0

        target_normal = max(
            -settings.force_maximum_normal_n,
            min(
                settings.force_maximum_normal_n,
                strength_mps * settings.force_per_mps_n,
            ),
        )
        self.last_normal_force_n = self.ramp(
            self.last_normal_force_n,
            target_normal,
            settings.force_normal_ramp_n_per_second,
            elapsed_seconds,
        )
        self.last_axial_force_n = self.ramp(
            self.last_axial_force_n,
            self.path_force_for_climb(
                strength_mps,
                aircraft_state,
                settings.force_maximum_normal_n,
            ),
            settings.force_normal_ramp_n_per_second,
            elapsed_seconds,
        )
        self.last_roll_moment_nm = self.ramp(
            self.last_roll_moment_nm,
            effect["roll_moment_nm"],
            settings.force_roll_ramp_nm_per_second,
            elapsed_seconds,
        )
        self.active_candidate_key = effect["candidate"]["key"]
        self.active_effect = effect["effect"]
        self.active_candidate_strength_mps = strength_mps

        message = (
            f"{self.active_effect} {self.active_candidate_key}: profile "
            f"{self.active_candidate_strength_mps:+.2f} m/s at "
            f"{aircraft_state.true_airspeed_mps * 3.6:.0f} km/h TAS; normal "
            f"{self.last_normal_force_n:+.0f} N, path "
            f"{self.last_axial_force_n:+.0f} N, roll "
            f"{self.last_roll_moment_nm:+.0f} Nm."
        )

        if self.active_effect == "Core":
            message += (
                f" Climb limit: {self.climb_limit_factor * 100:.0f}%."
            )

        return message

    def update_wave(
        self,
        aircraft_state,
        wave_map,
        settings,
        elapsed_seconds,
    ):
        self.rotor_target = 0.0

        if not settings.wave_force_enabled:
            self.ramp_wave_zero(
                settings.wave_force_normal_ramp_n_per_second,
                elapsed_seconds,
            )
            self.wave_gate_open = False
            self.wave_active_zone_kind = "None"
            self.wave_active_strength_mps = 0.0
            return "Wave force is off."

        # No hard environment gate here. WaveMap already folds the
        # environment verdict into each source's render strength (a
        # confirm window, an ineligible grace, then a fade), and the
        # emitted bands carry that fade, so a force computed from the
        # bands decays with them. Gating again here ramped the force
        # to zero at the separate gate-close rate in well under a
        # second while the map still showed the wave fading: lift
        # vanished under the glider in one step. Keep the flag for
        # diagnostics only.
        self.wave_gate_open = bool(
            wave_map is not None
            and wave_map.environment_eligible
        )

        if wave_map is None:
            self.ramp_wave_zero(
                settings.wave_force_normal_ramp_n_per_second,
                elapsed_seconds,
            )
            self.wave_active_zone_kind = "None"
            self.wave_active_strength_mps = 0.0
            return "Wave map unavailable. Ramping to zero."

        altitude_factor = getattr(wave_map, "altitude_factor", 1.0)

        if altitude_factor <= 0.0:
            self.ramp_wave_zero(
                settings.wave_force_normal_ramp_n_per_second,
                elapsed_seconds,
            )
            self.wave_active_zone_kind = "None"
            self.wave_active_strength_mps = 0.0
            return (
                "Wave gate open: glider altitude outside the wave "
                "vertical extent."
            )

        zone = self.find_wave_zone(aircraft_state, wave_map, settings)
        self.rotor_target = self.rotor_intensity(
            aircraft_state,
            wave_map,
            settings,
        ) * min(1.0, altitude_factor)

        if zone is None:
            self.ramp_wave_zero(
                settings.wave_force_normal_ramp_n_per_second,
                elapsed_seconds,
            )
            self.wave_active_zone_kind = "None"
            self.wave_active_strength_mps = 0.0
            return "Wave gate open: no lift, sink, or rotor zone contains the glider."

        strength_mps = zone["strength_mps"] * altitude_factor
        # The cap must never cut off lift the strength setting allows:
        # raising the wave strength raises the cap with it.
        maximum_normal_n = max(
            settings.wave_force_maximum_normal_n,
            settings.wave_strength_mps * settings.wave_force_per_mps_n,
        )
        target_normal = max(
            -maximum_normal_n,
            min(
                maximum_normal_n,
                strength_mps * settings.wave_force_per_mps_n,
            ),
        )
        self.last_wave_normal_force_n = self.ramp(
            self.last_wave_normal_force_n,
            target_normal,
            settings.wave_force_normal_ramp_n_per_second,
            elapsed_seconds,
        )
        self.last_wave_axial_force_n = self.ramp(
            self.last_wave_axial_force_n,
            self.path_force_for_climb(
                strength_mps,
                aircraft_state,
                maximum_normal_n,
            ),
            settings.wave_force_normal_ramp_n_per_second,
            elapsed_seconds,
        )
        self.wave_active_zone_kind = zone["kind"]
        self.wave_active_strength_mps = strength_mps

        return (
            f"Wave {zone['kind']}: profile {strength_mps:+.2f} m/s at "
            f"{aircraft_state.true_airspeed_mps * 3.6:.0f} km/h TAS; normal "
            f"{self.last_wave_normal_force_n:+.0f} N, path "
            f"{self.last_wave_axial_force_n:+.0f} N; altitude factor "
            f"{altitude_factor * 100:.0f}%."
        )

    def find_effect(self, aircraft_state, thermal_map, settings):
        effects = []

        for candidate in thermal_map.candidates:
            if candidate.get("status") != "Eligible":
                continue

            base = self.base_intensity(candidate)

            if base <= 0.0:
                continue

            distance = candidate.get("distance_m", float("inf"))
            core_radius_m = candidate.get("core_radius_m", 220.0)
            edge_fade_start_m = self.edge_fade_start_m(candidate, settings)

            if distance < core_radius_m:
                strength_mps = (
                    settings.thermal_strength_mps
                    * base
                    * self.core_factor(
                        distance,
                        core_radius_m,
                        edge_fade_start_m,
                    )
                )
                roll_moment_nm = self.roll_for_candidate(
                    candidate,
                    aircraft_state,
                    base,
                    settings,
                )
                effects.append(
                    {
                        "candidate": candidate,
                        "effect": "Core",
                        "strength_mps": strength_mps,
                        "roll_moment_nm": roll_moment_nm,
                    }
                )
            else:
                sink = self.sink_at(candidate, base, 0.0, 0.0, settings)

                if sink is not None:
                    strength_mps, direction = sink
                    effects.append(
                        {
                            "candidate": candidate,
                            "effect": "Sink",
                            "strength_mps": strength_mps,
                            "roll_moment_nm": 0.0,
                            "direction": direction,
                        }
                    )

        # Overlapping thermals are packed closely, so a neighbor's sink
        # ring would otherwise eat the edge of a core the glider is in.
        if any(effect["effect"] == "Core" for effect in effects):
            effects = [
                effect for effect in effects if effect["effect"] == "Core"
            ]
        else:
            effects = self.sink_with_enclosure(effects)

        return (
            None
            if not effects
            else max(
                effects,
                key=lambda effect: abs(effect["strength_mps"]),
            )
        )

    def sink_at(self, candidate, base, east_m, north_m, settings):
        """Sink from one thermal's ring at a point, or None outside it.

        The point is metres east and north of the glider. Returns the
        sink strength and the unit direction from the point to the
        thermal.
        """
        east_to_core = candidate.get("relative_east_m", 0.0) - east_m
        north_to_core = candidate.get("relative_north_m", 0.0) - north_m
        distance = math.hypot(east_to_core, north_to_core)
        sink_inner_m = candidate.get("sink_ring_inner_radius_m", 300.0)
        sink_outer_m = candidate.get("sink_ring_outer_radius_m", 500.0)

        if not sink_inner_m < distance < sink_outer_m:
            return None

        strength_mps = (
            -settings.thermal_strength_mps
            * (
                candidate.get("sink_strength_fraction")
                or settings.force_sink_strength_fraction
            )
            * base
            * math.sin(
                math.pi
                * (distance - sink_inner_m)
                / (sink_outer_m - sink_inner_m)
            )
        )

        return strength_mps, (
            east_to_core / distance,
            north_to_core / distance,
        )

    def sink_open_side(self, sinks):
        """How much of the sink survives where rings may enclose a point.

        Cloud streets have lift along the street and sink beside it. A
        glider between two cores of a street is in both sink rings, but
        they pull in opposite directions, so there it feels none. On a
        flank every ring lies on the same side and the sink stays full.
        `sinks` holds (strength, direction to the thermal) per ring.
        """
        if len(sinks) < 2:
            return 1.0

        weight = sum(abs(strength) for strength, _ in sinks)

        if weight <= 0.0:
            return 1.0

        east = sum(abs(strength) * direction[0] for strength, direction in sinks)
        north = sum(abs(strength) * direction[1] for strength, direction in sinks)

        return min(1.0, math.hypot(east, north) / weight)

    def sink_with_enclosure(self, effects):
        if len(effects) < 2:
            return effects

        open_side = self.sink_open_side(
            [
                (effect["strength_mps"], effect["direction"])
                for effect in effects
            ]
        )
        strongest = max(
            effects,
            key=lambda effect: abs(effect["strength_mps"]),
        )

        return [
            dict(
                strongest,
                strength_mps=strongest["strength_mps"] * open_side,
            )
        ]

    def find_wave_zone(self, aircraft_state, wave_map, settings):
        zones = []

        for band in wave_map.wave_bands:
            factor = self.zone_containment_factor(band, aircraft_state)

            if factor <= 0.0:
                continue

            sign = 1.0 if band["kind"] == "Lift" else -1.0
            zones.append(
                {
                    "kind": band["kind"],
                    "strength_mps": (
                        sign
                        * settings.wave_strength_mps
                        * band.get("strength", 0.0)
                        * factor
                    ),
                }
            )

        rotor = self.rotor_state(aircraft_state, wave_map, settings)

        if rotor is not None:
            zones.append(
                {
                    "kind": "Rotor",
                    "strength_mps": (
                        -settings.wave_strength_mps
                        * settings.wave_rotor_strength_fraction
                        * rotor["profile"]
                        * rotor["strength"]
                        * rotor["height_factor"]
                    ),
                }
            )

        return (
            None
            if not zones
            else max(zones, key=lambda zone: abs(zone["strength_mps"]))
        )

    def rotor_state(self, aircraft_state, wave_map, settings):
        """The rotor containing the glider, or None.

        `profile` runs from +1 (sink) on the downwind side to -1 (lift)
        on the upwind side, 0 in the middle.
        """
        if not settings.wave_rotor_enabled:
            return None

        height_factor = 1.0 - self.smoothstep(
            (aircraft_state.agl_m - WAVE_ROTOR_FULL_AGL_M)
            / (WAVE_ROTOR_TOP_AGL_M - WAVE_ROTOR_FULL_AGL_M)
        )

        if height_factor <= 0.0:
            return None

        best = None

        for zone in getattr(wave_map, "rotor_zones", ()):
            factor = self.zone_containment_factor(zone, aircraft_state)

            if factor <= 0.0:
                continue

            across = rotor_across(zone)
            candidate = {
                "profile": math.sin(0.5 * math.pi * across) * factor,
                "factor": factor,
                "strength": zone.get("strength", 0.0),
                "height_factor": height_factor,
            }

            if best is None or (
                candidate["factor"] * candidate["strength"]
                > best["factor"] * best["strength"]
            ):
                best = candidate

        return best

    def rotor_intensity(self, aircraft_state, wave_map, settings):
        rotor = self.rotor_state(aircraft_state, wave_map, settings)

        if rotor is None:
            return 0.0

        return rotor["factor"] * rotor["strength"] * rotor["height_factor"]

    def update_rotor_turbulence(self, settings, elapsed_seconds):
        """Sharp, irregular jolts in normal force, path force and roll."""
        rate = elapsed_seconds / 0.7
        self.rotor_level += (self.rotor_target - self.rotor_level) * min(
            1.0,
            rate,
        )
        self.rotor_active = self.rotor_target > 0.05

        if self.rotor_level < 0.001:
            self.rotor_level = 0.0
            self.last_rotor_normal_force_n = 0.0
            self.last_rotor_axial_force_n = 0.0
            self.last_rotor_roll_moment_nm = 0.0
            return

        amount = self.rotor_level * settings.wave_rotor_turbulence
        gust_n = (
            WAVE_ROTOR_GUST_PEAK_MPS
            * settings.wave_force_per_mps_n
            * amount
        )
        self.last_rotor_normal_force_n = (
            gust_n * self.gust_vertical.step(elapsed_seconds)
        )
        # Airspeed jumps: path force follows the vertical jolts loosely.
        self.last_rotor_axial_force_n = (
            0.4 * gust_n * self.gust_axial.step(elapsed_seconds)
        )
        self.last_rotor_roll_moment_nm = (
            0.6
            * settings.force_maximum_roll_moment_nm
            * amount
            * self.gust_roll.step(elapsed_seconds)
        )

    def zone_containment_factor(self, zone, aircraft_state):
        return zone_containment_factor(zone)

    def climb_factor(self, vertical_speed_fpm, settings):
        cutoff_fpm = float(
            getattr(settings, "force_climb_limit_fpm", 900.0)
        )
        fade_fpm = min(
            float(
                getattr(settings, "force_climb_limit_fade_fpm", 250.0)
            ),
            cutoff_fpm,
        )
        fade_start_fpm = max(0.0, cutoff_fpm - fade_fpm)
        climb_fpm = max(0.0, float(vertical_speed_fpm))

        if climb_fpm <= fade_start_fpm:
            return 1.0
        if climb_fpm >= cutoff_fpm:
            return 0.0

        return 1.0 - self.smoothstep(
            (climb_fpm - fade_start_fpm)
            / (cutoff_fpm - fade_start_fpm)
        )

    def base_intensity(self, candidate):
        return thermal_intensity(candidate)

    def core_factor(self, distance, radius, edge_fade_start_m):
        return core_lift_factor(distance, radius, edge_fade_start_m)

    def edge_fade_start_m(self, candidate, settings):
        """Where the core starts fading to its edge.

        The configured distance was chosen for the terrain model's small
        cores. A cloud-sized core needs it to scale, or the fade starts a
        fifth of the way out and swallows most of the lift area.
        """
        fraction = candidate.get("edge_fade_fraction")

        if fraction is None:
            return settings.force_core_edge_fade_start_m

        return candidate.get("core_radius_m", 220.0) * fraction

    def path_force_for_climb(self, climb_mps, aircraft_state, maximum_n):
        """Force along the flight path that lifts the glider at climb_mps.

        Thermal and wave lift are both rising air: the air raises the
        glider at its own vertical speed however fast or steeply the
        glider flies, so the power it adds is mass * g * climb and the
        force delivering that power falls as true airspeed rises. The
        previous fixed force added power proportional to airspeed
        instead, so climb grew with speed and rewarded fast, steeply
        banked circles over the slow 30-40 degree circle that actually
        climbs best.

        Sign follows the axial/normal pairing this backend was
        calibrated with: a positive climb pushes the axial force
        negative.
        """
        airspeed_mps = max(
            float(getattr(aircraft_state, "true_airspeed_mps", 0.0)),
            THERMAL_FORCE_MINIMUM_AIRSPEED_MPS,
        )
        mass_kg = float(getattr(aircraft_state, "mass_kg", 0.0))

        if mass_kg <= 0.0:
            mass_kg = THERMAL_FORCE_FALLBACK_MASS_KG

        magnitude_n = (
            mass_kg
            * STANDARD_GRAVITY_MPS2
            * climb_mps
            / airspeed_mps
        )

        return -max(-maximum_n, min(maximum_n, magnitude_n))

    def roll_for_candidate(self, candidate, aircraft_state, base, settings):
        heading = math.radians(
            getattr(aircraft_state, "true_heading_degrees", 0.0)
        )
        east = math.cos(heading) * settings.force_roll_sample_half_span_m
        north = -math.sin(heading) * settings.force_roll_sample_half_span_m
        edge_fade_start_m = self.edge_fade_start_m(candidate, settings)
        right = self.wing_factor(
            candidate,
            east,
            north,
            edge_fade_start_m,
        )
        left = self.wing_factor(
            candidate,
            -east,
            -north,
            edge_fade_start_m,
        )
        differential = settings.thermal_strength_mps * base * (right - left)
        moment = (
            -differential
            * settings.force_roll_moment_per_mps_nm
            * math.cos(math.radians(aircraft_state.roll_degrees))
        )

        return max(
            -settings.force_maximum_roll_moment_nm,
            min(settings.force_maximum_roll_moment_nm, moment),
        )

    def wing_factor(self, candidate, east, north, edge_fade_start_m):
        distance = math.hypot(
            east - candidate["relative_east_m"],
            north - candidate["relative_north_m"],
        )
        return self.core_factor(
            distance,
            candidate.get("core_radius_m", 220.0),
            edge_fade_start_m,
        )

    def apply_forces(self):
        try:
            total_normal_n = (
                self.last_normal_force_n
                + self.last_wave_normal_force_n
                + self.last_rotor_normal_force_n
            )
            total_axial_n = (
                self.last_axial_force_n
                + self.last_wave_axial_force_n
                + self.last_rotor_axial_force_n
            )
            xp.setDataf(
                self.normal_force_dataref,
                xp.getDataf(self.normal_force_dataref) + total_normal_n,
            )
            xp.setDataf(
                self.axial_force_dataref,
                xp.getDataf(self.axial_force_dataref) + total_axial_n,
            )
            xp.setDataf(
                self.roll_moment_dataref,
                xp.getDataf(self.roll_moment_dataref)
                + self.last_roll_moment_nm
                + self.last_rotor_roll_moment_nm,
            )
        except Exception as error:
            self.clear_applied_state()
            self.message = f"Force update failed: {error}"
            print(f"[Updraft] {self.message}")

    def ramp_thermal_zero(self, settings, elapsed_seconds):
        self.last_normal_force_n = self.ramp(
            self.last_normal_force_n,
            0.0,
            settings.force_normal_ramp_n_per_second,
            elapsed_seconds,
        )
        self.last_axial_force_n = self.ramp(
            self.last_axial_force_n,
            0.0,
            settings.force_normal_ramp_n_per_second,
            elapsed_seconds,
        )
        self.last_roll_moment_nm = self.ramp(
            self.last_roll_moment_nm,
            0.0,
            settings.force_roll_ramp_nm_per_second,
            elapsed_seconds,
        )
        self.active_candidate_key = None
        self.active_effect = "None"
        self.active_candidate_strength_mps = 0.0

    def ramp_wave_zero(self, rate_n_per_second, elapsed_seconds):
        self.last_wave_normal_force_n = self.ramp(
            self.last_wave_normal_force_n,
            0.0,
            rate_n_per_second,
            elapsed_seconds,
        )
        self.last_wave_axial_force_n = self.ramp(
            self.last_wave_axial_force_n,
            0.0,
            rate_n_per_second,
            elapsed_seconds,
        )

    def ramp(self, current, target, rate, elapsed_seconds):
        delta = rate * max(0.0, min(float(elapsed_seconds), 0.1))
        return (
            min(current + delta, target)
            if current < target
            else max(current - delta, target)
        )

    def clear(self, message="Force effects cleared."):
        self.roll_calibration_remaining_seconds = 0.0
        self.clear_applied_state()
        self.climb_limit_factor = 1.0
        self.wave_gate_open = False
        self.wave_active_zone_kind = "None"
        self.wave_active_strength_mps = 0.0
        self.message = message

    def clear_applied_state(self):
        self.last_normal_force_n = 0.0
        self.last_axial_force_n = 0.0
        self.last_roll_moment_nm = 0.0
        self.last_wave_normal_force_n = 0.0
        self.last_wave_axial_force_n = 0.0
        self.last_rotor_normal_force_n = 0.0
        self.last_rotor_axial_force_n = 0.0
        self.last_rotor_roll_moment_nm = 0.0
        self.rotor_target = 0.0
        self.rotor_level = 0.0
        self.rotor_active = False
        self.active_candidate_key = None
        self.active_effect = "None"
        self.active_candidate_strength_mps = 0.0

    def smoothstep(self, value):
        value = max(0.0, min(1.0, value))
        return value * value * (3.0 - (2.0 * value))