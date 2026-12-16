"""Stable world-fixed thermal candidate generation and lifecycle management."""

import hashlib
import math

from .constants import (
    CLOUD_LIFECYCLE_DECAY_SECONDS,
    CLOUD_LIFECYCLE_DORMANT_FLOOR,
    CLOUD_LIFECYCLE_DORMANT_SECONDS,
    CLOUD_LIFECYCLE_GROW_SECONDS,
    CLOUD_LIFECYCLE_MATURE_SECONDS,
    CLOUD_LIFECYCLE_PULSE_DEPTH,
    CLOUD_SHADE_FULL_OPACITY_DEPTH_M,
    CLOUD_SHADE_LAG_SAMPLES,
    CLOUD_SHADE_MAX_OFFSET_M,
    CLOUD_SHADE_MAX_SUPPRESSION,
    CLOUD_SHADE_MIN_ELEVATION_DEGREES,
    CLOUD_SHADE_RECOVERY_SECONDS,
    CLOUD_WINDWARD_BIAS,
    CLOUD_WINDWARD_FULL_WIND_MPS,
    CLOUD_WINDWARD_MIN_WIND_MPS,
    CLOUD_WINDWARD_PROBE_DISTANCE_M,
    CLOUD_THERMAL_CORE_EDGE_FADE_FRACTION,
    CLOUD_THERMAL_COVERAGE_RATE,
    CLOUD_THERMAL_CORE_RADIUS_MAX_M,
    CLOUD_THERMAL_CORE_RADIUS_MIN_M,
    CLOUD_THERMAL_FULL_CELL_COVER,
    CLOUD_THERMAL_MAX_CORES,
    CLOUD_THERMAL_MINIMUM_SPACING_M,
    CLOUD_THERMAL_PLACEMENT_JITTER,
    CLOUD_THERMAL_PLACEMENT_RADIUS_M,
    CLOUD_THERMAL_PLACEMENT_SPACING_M,
    CLOUD_THERMAL_REDERIVE_DISTANCE_M,
    CLOUD_THERMAL_REDERIVE_INTERVAL_SECONDS,
    CLOUD_THERMAL_SOURCE_HOLD_SECONDS,
    CLOUD_THERMAL_MAX_COVER,
    CLOUD_THERMAL_MAX_DEPTH_M,
    CLOUD_THERMAL_LAYER_MATCH_MARGIN_M,
    CLOUD_THERMAL_MAX_PRECIPITATION,
    CLOUD_THERMAL_STORM_MAX_DEPTH_M,
    CLOUD_THERMAL_STORM_SINK_FRACTION,
    CLOUD_THERMAL_STORM_SINK_RING_OUTER_MULTIPLIER,
    CLOUD_THERMAL_STORM_VIGOUR_FACTOR,
    CLOUD_THERMAL_MAX_VIGOUR,
    CLOUD_THERMAL_MIN_BASE_AGL_M,
    CLOUD_THERMAL_MIN_COVER,
    CLOUD_THERMAL_MIN_DEPTH_M,
    CLOUD_THERMAL_MIN_VIGOUR,
    CLOUD_THERMAL_STRATUS_MIN_BASE_AGL_M,
    CLOUD_THERMAL_STRATUS_MIN_DEPTH_M,
    CLOUD_THERMAL_STRATUS_SCATTERED_COVERAGE_PERCENT,
    CLOUD_THERMAL_TYPE_FACTOR_STRATUS_MAX,
    CLOUD_THERMAL_TYPE_FACTOR_UNCLASSIFIED,
    CLOUD_THERMAL_SINK_RING_INNER_MULTIPLIER,
    CLOUD_THERMAL_SINK_RING_OUTER_MULTIPLIER,
    CLOUD_THERMAL_BASE_FULL_AGL_M,
    CLOUD_THERMAL_BASE_NONE_AGL_M,
    CLOUD_THERMAL_IN_CLOUD_LIFT_MAX_FACTOR,
    CLOUD_THERMAL_IN_CLOUD_LIFT_SCALE_HEIGHT_M,
    CLOUD_THERMAL_LCL_FADE_M,
    CLOUD_THERMAL_LCL_MARGIN_M,
    CLOUD_THERMAL_LCL_MIN_FACTOR,
    CLOUD_THERMAL_STORM_IN_CLOUD_LIFT_SCALE_HEIGHT_M,
    CLOUD_THERMAL_STRONG_DEPTH_M,
    THERMAL_CANDIDATE_FADE_SECONDS,
    THERMAL_CANDIDATE_RETENTION_MARGIN_M,
    THERMAL_ENVIRONMENT_CONFIRM_SECONDS,
    THERMAL_ENVIRONMENT_FADE_SECONDS,
    THERMAL_GEOMETRY_TRANSITION_SECONDS,
    THERMAL_PLACEMENT_TRANSITION_SECONDS,
    THERMAL_CORE_RADIUS_MAX_M,
    THERMAL_CORE_RADIUS_MIN_M,
    THERMAL_DRIFT_MAX_DISTANCE_M,
    THERMAL_DRIFT_MAX_TRANSPORT_SECONDS,
    THERMAL_DRIFT_REFERENCE_CLIMB_MPS,
    THERMAL_LIFECYCLE_DECAY_SECONDS,
    THERMAL_LIFECYCLE_DORMANT_SECONDS,
    THERMAL_LIFECYCLE_GROW_SECONDS,
    THERMAL_LIFECYCLE_MATURE_SECONDS,
    THERMAL_MAX_HEIGHT_AGL_M,
    THERMAL_MICROCLIMATE_COARSE_SCALE_M,
    THERMAL_MICROCLIMATE_COARSE_WEIGHT,
    THERMAL_MICROCLIMATE_FINE_SCALE_M,
    THERMAL_MICROCLIMATE_FINE_WEIGHT,
    THERMAL_MICROCLIMATE_FINE_WIND_REDUCTION_MPS,
    THERMAL_MICROCLIMATE_MAX_FACTOR,
    THERMAL_MICROCLIMATE_MID_SCALE_M,
    THERMAL_MICROCLIMATE_MID_WEIGHT,
    THERMAL_MICROCLIMATE_MIN_FACTOR,
    THERMAL_MIN_SUN_ELEVATION_DEGREES,
    THERMAL_SUN_FULL_ELEVATION_DEGREES,
    THERMAL_TEMPERATURE_FULL_C,
    THERMAL_TEMPERATURE_MIN_FACTOR,
    THERMAL_TEMPERATURE_NONE_C,
    THERMAL_SKY_BLOCKED_TRANSMISSION,
    THERMAL_SKY_CIRRUS_BLOCKING,
    THERMAL_SKY_FULL_TRANSMISSION,
    THERMAL_OVERCAST_COVERAGE_PERCENT,
    THERMAL_SINK_RING_INNER_RADIUS_MULTIPLIER,
    THERMAL_SINK_RING_OUTER_RADIUS_MULTIPLIER,
    THERMAL_TOP_FADE_START_FRACTION,
)


def thermal_intensity(candidate):
    """Share of the thermal strength setting felt at the core centre.

    Combines the thermal's life cycle, weather, placement quality, the
    fade near its top and the lift boost inside a cloud. The force
    backend and the published core lift both use it.
    """
    height = candidate.get("thermal_height_agl_m")
    maximum = candidate.get("max_height_agl_m")

    if height is None or maximum is None or height >= maximum:
        return 0.0

    fade_start = maximum * 0.85
    fade = min(1.0, max(0.0, (height - fade_start) / (maximum - fade_start)))
    vertical_factor = 1.0 - fade * fade * (3.0 - 2.0 * fade)
    placement_quality = max(
        0.0,
        float(candidate.get("placement_quality", 1.0)),
    )

    return (
        candidate.get("lifecycle_factor", 0.0)
        * vertical_factor
        * candidate.get("in_cloud_lift_factor", 1.0)
        * candidate.get("environment_factor", 1.0)
        * placement_quality
        * candidate.get("fade_factor", 1.0)
    )


def core_lift_factor(distance_m, core_radius_m, edge_fade_start_m):
    """Fraction of core lift felt at this distance from the core centre.

    The one definition of the core profile: a Gaussian at half strength
    on the core radius, faded to zero over the outer part of the core so
    entry and exit are smooth. Both the map and the force backend use
    it, so the diagnostic figures describe the force actually applied.
    """
    if core_radius_m <= 0.0 or distance_m >= core_radius_m:
        return 0.0

    edge_start_m = min(max(0.0, edge_fade_start_m), core_radius_m)
    bell = math.exp(
        -math.log(2.0) * (distance_m / core_radius_m) ** 2
    )

    if distance_m <= edge_start_m:
        return bell

    if edge_start_m >= core_radius_m:
        return 0.0

    fade = (distance_m - edge_start_m) / (
        core_radius_m - edge_start_m
    )
    fade = max(0.0, min(1.0, fade))

    return bell * (1.0 - (fade * fade * (3.0 - (2.0 * fade))))


class ThermalMap:
    EARTH_RADIUS_M = 6371000.0
    SEARCH_RADIUS_M = 3600.0
    OPPORTUNITY_GRID_SPACING_M = 400.0
    OPPORTUNITY_PROBES_PER_TICK = 4
    OPPORTUNITY_REFRESH_DISTANCE_M = 1200.0
    CANDIDATE_RETENTION_RADIUS_M = (
        max(CLOUD_THERMAL_PLACEMENT_RADIUS_M, SEARCH_RADIUS_M)
        + THERMAL_CANDIDATE_RETENTION_MARGIN_M
    )
    CELL_RETENTION_RADIUS_M = 6000.0
    MINIMUM_CANDIDATE_SPACING_M = 800.0
    MINIMUM_SPAWN_DISTANCE_FROM_AIRCRAFT_M = 600.0
    MAX_CANDIDATES = 8
    PLACEMENT_QUALITY_MINIMUM = 0.65
    PLACEMENT_QUALITY_MAXIMUM = 1.35
    PLACEMENT_SLOPE_EFFECT = 0.35
    MIN_THERMAL_CEILING_AGL_M = 600.0

    def __init__(self):
        self.candidates = []
        self.message = "Waiting for aircraft position."
        self._reference_latitude_degrees = None
        self._reference_longitude_degrees = None
        self.scan_center_east_m = None
        self.scan_center_north_m = None
        self.opportunity_cells = {}
        self.scan_keys = []
        self.next_scan_index = 0
        self.scan_generation_complete = False
        self.lifecycle_elapsed_seconds = 0.0
        self.source = "terrain"
        self.regime_detail = "Waiting for weather."
        self._cloud_revision = -1
        self._cloud_derive_seconds = CLOUD_THERMAL_REDERIVE_INTERVAL_SECONDS
        self._cloud_origin = None
        self._source_change_seconds = 0.0
        # Frame that moves with the cloud wind, so a drifting cloud keeps
        # its cells and therefore its identity.
        self._advect_east_m = 0.0
        self._advect_north_m = 0.0
        self._cloud_cells = {}
        self._cloud_offsets = {}
        self._next_cloud_id = 0
        self._pulse_offsets = {}
        self._terrain_refresh_seconds = 0.0
        # Shared environment-gate state (see `_apply_environment_gate`):
        # None until the first tick, so the first verdict applies at
        # once instead of fading in thermals nobody has seen yet.
        self._environment_factor_value = None
        self._environment_rejected = False
        self._environment_rejected_status = None
        self._environment_close_reason = None
        self._environment_close_seconds = 0.0

    def update(
        self,
        latitude_degrees,
        longitude_degrees,
        altitude_msl_m,
        terrain_state,
        weather_state,
        settings,
        elapsed_seconds,
        cloud_radar=None,
    ):
        self.lifecycle_elapsed_seconds += max(0.0, elapsed_seconds)
        wind_east, wind_north = self._cloud_motion(weather_state)
        self._advect_east_m += wind_east * max(0.0, elapsed_seconds)
        self._advect_north_m += wind_north * max(0.0, elapsed_seconds)
        self._cloud_derive_seconds += max(0.0, elapsed_seconds)
        self._terrain_refresh_seconds += max(0.0, elapsed_seconds)

        if self._reference_latitude_degrees is None:
            self._reference_latitude_degrees = latitude_degrees
            self._reference_longitude_degrees = longitude_degrees

        east, north = self._to_local_meters(
            latitude_degrees,
            longitude_degrees,
        )

        # Past retention a candidate fades out below rather than vanishing
        # in one tick at the edge of what the glider can see.
        for candidate in self.candidates:
            if math.hypot(
                candidate["base_east_m"] - east,
                candidate["base_north_m"] - north,
            ) > self.CANDIDATE_RETENTION_RADIUS_M:
                self._begin_candidate_fade(candidate)

        self._start_scan_if_needed(east, north)
        just_completed = self._scan_due_cells(
            terrain_state,
            altitude_msl_m,
        )

        source = self._stable_source(
            self._thermal_source(weather_state, settings, cloud_radar),
            elapsed_seconds,
        )

        if source != self.source:
            # Never carry candidates across a regime change as live
            # thermals; a blue thermal is not a cloud thermal that lost
            # its cloud. The old regime's candidates fade out in place
            # instead of popping off the display in one tick.
            for candidate in self.candidates:
                self._begin_candidate_fade(candidate)
            self._cloud_revision = -1
            self._cloud_origin = None
            self.source = source

        if source == "cloud":
            self._select_cloud_candidates(
                east,
                north,
                altitude_msl_m,
                weather_state,
                settings,
                cloud_radar,
            )
        elif just_completed or (
            self.scan_generation_complete
            and not any(
                not candidate.get("fading") for candidate in self.candidates
            )
        ):
            self._select_candidates(
                east,
                north,
                altitude_msl_m,
                weather_state,
                settings,
                cloud_radar,
            )

        if self.source != "cloud":
            self._refresh_terrain_candidates(
                weather_state,
                settings,
                cloud_radar,
            )
            for candidate in self.candidates:
                if self._rained_on(
                    candidate["latitude"],
                    candidate["longitude"],
                    cloud_radar,
                ):
                    self._begin_candidate_fade(candidate)

        self._apply_environment_gate(weather_state, settings, elapsed_seconds)
        self._advance_candidate_fades(elapsed_seconds)
        self._update_drifted_positions(
            east,
            north,
            altitude_msl_m,
            weather_state,
            settings,
            elapsed_seconds,
        )

        scanned = sum(
            self.opportunity_cells[key]["attempted"]
            for key in self.scan_keys
            if key in self.opportunity_cells
        )
        state = "complete" if self.scan_generation_complete else "in progress"

        if self.source == "cloud":
            self.message = (
                f"Cloud-marked thermals: {len(self.candidates)} working "
                f"cores under detected cumulus. {self.regime_detail} "
                f"Terrain opportunity scan {state} and held for blue days."
            )
        else:
            self.message = (
                f"Blue thermals from terrain: opportunity scan {state}; "
                f"{scanned}/{len(self.scan_keys)} cells. "
                f"{self.regime_detail}"
            )

    @staticmethod
    def _begin_candidate_fade(candidate):
        """Mark a candidate to fade out instead of disappearing at once.

        Idempotent: a candidate already fading keeps its current factor,
        so the fade clock is never restarted by repeated marks.
        Re-selection carries the current factor over and resumes fading
        in (see `_carry_over_fade`).
        """
        candidate["fading"] = True
        candidate.setdefault("fade_factor", 1.0)

    def _advance_candidate_fades(self, elapsed_seconds):
        """Run every candidate's fade clock, in or out.

        New candidates spawn at fade_factor 0 and ramp up over
        THERMAL_CANDIDATE_FADE_SECONDS; fading candidates ramp down at
        the same rate and are dropped at zero. Symmetric, so a thermal
        neither pops in nor pops out.
        """
        step = max(0.0, elapsed_seconds) / max(
            0.001, THERMAL_CANDIDATE_FADE_SECONDS
        )
        retained = []

        for candidate in self.candidates:
            if candidate.get("fading"):
                candidate["fade_factor"] = max(
                    0.0, candidate.get("fade_factor", 1.0) - step
                )

                if candidate["fade_factor"] <= 0.0:
                    continue
            elif candidate.get("fade_factor", 1.0) < 1.0:
                candidate["fade_factor"] = min(
                    1.0, candidate.get("fade_factor", 1.0) + step
                )

            retained.append(candidate)

        self.candidates = retained

    def _carry_over_fade(self, selected):
        """Keep a reselected candidate's fade level across a rebuild.

        Selection creates fresh candidate dicts (constructor fade 0);
        without this every cloud re-derive would restart every thermal's
        fade-in, and a fading thermal that gets reselected would pop
        back to full strength. A reselected candidate resumes fading in
        from whatever level it had reached. Keys with no predecessor
        keep the constructor's spawn factor of 0.
        """
        previous = {candidate["key"]: candidate for candidate in self.candidates}

        for candidate in selected:
            old = previous.get(candidate["key"])

            if old is not None:
                candidate["fade_factor"] = old.get("fade_factor", 1.0)
                candidate["fading"] = False
                # The fresh dict carries the newly measured placement
                # quality as its target; the applied value resumes from
                # the old one and eases toward it in
                # `_update_drifted_positions`, so a shade or vigour
                # re-measurement cannot step the strength in one tick.
                candidate["placement_quality"] = old.get(
                    "placement_quality",
                    candidate.get("placement_quality", 1.0),
                )
                # Same for the measured geometry: the fresh dict holds
                # the new radii/top as targets, the applied values
                # resume from the old ones and ease over in
                # `_update_drifted_positions`.
                for key in (
                    "base_core_radius_m",
                    "base_sink_ring_inner_radius_m",
                    "base_sink_ring_outer_radius_m",
                    "max_height_agl_m",
                ):
                    if key in old:
                        candidate[key] = old[key]

        return selected

    def _retain_fading_candidates(
        self, selected, aircraft_east, aircraft_north
    ):
        """Keep not-reselected old candidates as fading, while near.

        Selection rebuilds the candidate list wholesale; without this a
        thermal the new selection happens to drop (a changed cloud
        sample, a spacing neighbour, a stale scan cell) vanished in one
        tick even with the glider inside it. Candidates beyond retention
        on both their base and their drawn (drifted) position are still
        dropped outright: the glider cannot see them anyway.
        """
        selected_keys = {candidate["key"] for candidate in selected}

        for old in self.candidates:
            if old["key"] in selected_keys:
                continue

            base_distance_m = math.hypot(
                old["base_east_m"] - aircraft_east,
                old["base_north_m"] - aircraft_north,
            )
            drawn_distance_m = old.get("distance_m")

            if base_distance_m <= self.CANDIDATE_RETENTION_RADIUS_M or (
                drawn_distance_m is not None
                and drawn_distance_m <= self.CANDIDATE_RETENTION_RADIUS_M
            ):
                self._begin_candidate_fade(old)
                selected.append(old)

        return selected

    def _start_scan_if_needed(self, east, north):
        if (
            self.scan_center_east_m is not None
            and math.hypot(
                east - self.scan_center_east_m,
                north - self.scan_center_north_m,
            )
            < self.OPPORTUNITY_REFRESH_DISTANCE_M
        ):
            return

        spacing = self.OPPORTUNITY_GRID_SPACING_M
        center_x = round(east / spacing)
        center_y = round(north / spacing)
        radius = math.ceil(self.SEARCH_RADIUS_M / spacing)
        keys = []

        for x_index in range(center_x - radius, center_x + radius + 1):
            for y_index in range(center_y - radius, center_y + radius + 1):
                cell_east = x_index * spacing
                cell_north = y_index * spacing

                if (
                    math.hypot(cell_east - east, cell_north - north)
                    > self.SEARCH_RADIUS_M
                ):
                    continue

                key = f"opportunity:{x_index}:{y_index}"

                if key not in self.opportunity_cells:
                    latitude, longitude = self._to_world_coordinates(
                        cell_east,
                        cell_north,
                    )
                    self.opportunity_cells[key] = {
                        "key": key,
                        "east_m": cell_east,
                        "north_m": cell_north,
                        "latitude": latitude,
                        "longitude": longitude,
                        "sample": None,
                        "attempted": False,
                    }

                keys.append(key)

        self.scan_keys = sorted(
            keys,
            key=lambda key: (
                self.opportunity_cells[key]["attempted"],
                key,
            ),
        )
        self.opportunity_cells = {
            key: cell
            for key, cell in self.opportunity_cells.items()
            if math.hypot(
                cell["east_m"] - east,
                cell["north_m"] - north,
            )
            <= self.CELL_RETENTION_RADIUS_M
        }
        self.next_scan_index = 0
        self.scan_generation_complete = all(
            self.opportunity_cells[key]["attempted"]
            for key in self.scan_keys
            if key in self.opportunity_cells
        )
        self.scan_center_east_m = east
        self.scan_center_north_m = north

    def _scan_due_cells(self, terrain, altitude_msl_m):
        if not terrain.available or self.scan_generation_complete:
            return False

        probes = 0

        while (
            probes < self.OPPORTUNITY_PROBES_PER_TICK
            and self.next_scan_index < len(self.scan_keys)
        ):
            key = self.scan_keys[self.next_scan_index]
            self.next_scan_index += 1

            if key not in self.opportunity_cells:
                continue

            cell = self.opportunity_cells[key]

            if cell["attempted"]:
                continue

            cell["sample"] = terrain.sample_location(
                cell["latitude"],
                cell["longitude"],
                altitude_msl_m,
            )
            cell["attempted"] = True
            probes += 1

        if self.next_scan_index >= len(self.scan_keys) or all(
            self.opportunity_cells[k]["attempted"]
            for k in self.scan_keys
            if k in self.opportunity_cells
        ):
            self.scan_generation_complete = True
            return True

        return False

    def _calculate_thermal_ceiling_agl(self, weather):
        if weather is None or not weather.available:
            return THERMAL_MAX_HEIGHT_AGL_M

        for cloud in weather.cloud_layers:
            if (
                cloud.get("type") == "Cumulus"
                and cloud.get("base_msl_m") is not None
            ):
                layer_agl = cloud["base_msl_m"] - weather.ground_msl_m
                if (
                    self.MIN_THERMAL_CEILING_AGL_M
                    <= layer_agl
                    < CLOUD_THERMAL_BASE_NONE_AGL_M
                ):
                    return min(
                        layer_agl + 100.0,
                        THERMAL_MAX_HEIGHT_AGL_M,
                    )

        spread = max(
            0.0,
            weather.temperature_c - weather.dewpoint_c,
        )
        calculated_agl = spread * 125.0

        return max(
            self.MIN_THERMAL_CEILING_AGL_M,
            min(
                calculated_agl + 100.0,
                THERMAL_MAX_HEIGHT_AGL_M,
            ),
        )

    def _select_candidates(
        self,
        aircraft_east,
        aircraft_north,
        altitude_msl_m,
        weather,
        settings,
        cloud_radar=None,
    ):
        selected = []
        selected_keys = set()
        ceiling_agl_m = self._calculate_thermal_ceiling_agl(weather)

        for old in self.candidates:
            if old["key"] not in self.opportunity_cells:
                continue

            cell = self.opportunity_cells[old["key"]]
            if cell["sample"] is None or cell["sample"]["is_wet"]:
                continue

            if self._rained_on(
                cell["latitude"],
                cell["longitude"],
                cloud_radar,
            ):
                continue

            old_drift_east, old_drift_north, _, _ = (
                self._drift_offset(
                    old["terrain_elevation_msl_m"],
                    altitude_msl_m,
                    weather,
                )
            )

            distance_to_aircraft = math.hypot(
                old["base_east_m"] + old_drift_east - aircraft_east,
                old["base_north_m"] + old_drift_north - aircraft_north,
            )

            if distance_to_aircraft > self.CANDIDATE_RETENTION_RADIUS_M:
                continue

            quality, detail = self._shaded_quality(
                cell,
                *self._placement_quality(cell, weather, settings),
                weather,
                cloud_radar,
            )

            candidate = self._make_candidate(
                cell,
                quality,
                detail,
                aircraft_east,
                aircraft_north,
                ceiling_agl_m,
            )
            selected.append(candidate)
            selected_keys.add(old["key"])

        scored = []

        for key in self.scan_keys:
            if key in selected_keys or key not in self.opportunity_cells:
                continue

            cell = self.opportunity_cells[key]

            if cell["sample"] is None or cell["sample"]["is_wet"]:
                continue

            if self._rained_on(
                cell["latitude"],
                cell["longitude"],
                cloud_radar,
            ):
                continue

            quality, detail = self._shaded_quality(
                cell,
                *self._placement_quality(cell, weather, settings),
                weather,
                cloud_radar,
            )
            scored.append((quality, key, cell, detail))

        for quality, key, cell, detail in sorted(
            scored,
            key=lambda item: (-item[0], item[1]),
        ):
            if len(selected) >= self.MAX_CANDIDATES:
                break

            geometry = self._geometry_for_key(key)
            drift_east, drift_north, _, _ = self._drift_offset(
                cell["sample"]["elevation_msl_m"],
                altitude_msl_m,
                weather,
            )

            if (
                math.hypot(
                    cell["east_m"] + drift_east - aircraft_east,
                    cell["north_m"] + drift_north - aircraft_north,
                )
                < self.MINIMUM_SPAWN_DISTANCE_FROM_AIRCRAFT_M
            ):
                continue

            if any(
                math.hypot(
                    cell["east_m"] - chosen["base_east_m"],
                    cell["north_m"] - chosen["base_north_m"],
                )
                < max(
                    self.MINIMUM_CANDIDATE_SPACING_M,
                    geometry["sink_ring_inner_radius_m"]
                    + chosen["sink_ring_inner_radius_m"],
                )
                for chosen in selected
            ):
                continue

            selected.append(
                self._make_candidate(
                    cell,
                    quality,
                    detail,
                    aircraft_east,
                    aircraft_north,
                    ceiling_agl_m,
                )
            )

        self.candidates = self._retain_fading_candidates(
            self._carry_over_fade(selected),
            aircraft_east,
            aircraft_north,
        )

    def _refresh_terrain_candidates(self, weather, settings, cloud_radar):
        """Keep terrain thermals current between scans.

        Selection runs once per scan, so without this the lifecycle and
        the cloud shade on a thermal stay as they were at that moment.
        """
        due = (
            self._terrain_refresh_seconds
            >= CLOUD_THERMAL_REDERIVE_INTERVAL_SECONDS
        )

        if due:
            self._terrain_refresh_seconds = 0.0

        for candidate in self.candidates:
            phase, factor, seconds = self._lifecycle_for_key(candidate["key"])
            candidate["lifecycle_phase"] = phase
            candidate["lifecycle_factor"] = factor
            candidate["lifecycle_seconds"] = seconds
            cell = self.opportunity_cells.get(candidate["key"])

            if not due or cell is None or cell["sample"] is None:
                continue

            quality, detail = self._shaded_quality(
                cell,
                *self._placement_quality(cell, weather, settings),
                weather,
                cloud_radar,
            )
            # Only the target moves here; the applied quality eases
            # toward it every tick in `_update_drifted_positions`.
            candidate["placement_quality_target"] = quality
            candidate["placement_detail"] = detail

    def _shaded_quality(self, cell, quality, detail, weather, cloud_radar):
        """Thin out terrain thermals on ground that cloud shadow cooled."""
        layers = [
            layer
            for layer in getattr(weather, "cloud_layers", None) or []
            if layer.get("type") != "Cirrus"
            and layer.get("base_msl_m") is not None
        ]

        if not layers:
            return quality, detail

        base_agl_m = min(layer["base_msl_m"] for layer in layers) - getattr(
            weather,
            "ground_msl_m",
            0.0,
        )
        shade = self._ground_shade(
            cell["east_m"],
            cell["north_m"],
            max(0.0, base_agl_m),
            weather,
            cloud_radar,
        )

        if shade <= 0.0:
            return quality, detail

        return (
            quality * (1.0 - (CLOUD_SHADE_MAX_SUPPRESSION * shade)),
            f"{detail}; cloud shade {shade * 100:.0f}%",
        )

    def _rained_on(self, latitude, longitude, cloud_radar):
        """Radar shows rain here; the air under a rain shaft sinks."""
        if cloud_radar is None or not cloud_radar.available:
            return False

        sample = cloud_radar.sample_at(latitude, longitude)

        return (
            sample is not None
            and sample["precipitation_ratio"] > CLOUD_THERMAL_MAX_PRECIPITATION
        )

    # Cloud-marked thermals ----------------------------------------------

    def _stable_source(self, proposed, elapsed_seconds):
        """Hold cloud mode briefly against a contrary verdict.

        Switching source clears every candidate, so a single disagreeing
        tick emptied a sky that had just filled. Gaining cloud thermals
        is immediate; losing them has to be sustained.
        """
        if proposed == self.source:
            self._source_change_seconds = 0.0
            return self.source

        if self.source != "cloud":
            return proposed

        self._source_change_seconds += max(0.0, elapsed_seconds)

        if self._source_change_seconds < CLOUD_THERMAL_SOURCE_HOLD_SECONDS:
            return self.source

        self._source_change_seconds = 0.0
        return proposed

    def _thermal_source(self, weather, settings, cloud_radar):
        """Decide whether cloud or terrain places the thermals.

        The radar is trusted over the reported layer type. X-Plane names
        the region's layer, and demanding it say "Cumulus" left working
        skies - cloud streets especially - falling back to terrain with
        cloud plainly overhead. Only an overcast sky, a thunderstorm or
        rain rules cloud thermals out here; everything else is judged
        per sample by `_cloud_signature`.
        """
        if not settings.cloud_thermals_enabled:
            self.regime_detail = "Cloud thermals disabled."
            return "terrain"

        if cloud_radar is None or not cloud_radar.available:
            self.regime_detail = "No cloud radar data; using terrain."
            return "terrain"

        if weather is not None and weather.available:
            for layer in weather.cloud_layers:
                if (
                    layer["type"] == "Cumulonimbus"
                    and not settings.cloud_thermal_storms_enabled
                ):
                    self.regime_detail = (
                        "Cumulonimbus reported; storms disabled."
                    )
                    return "terrain"

                if (
                    layer["type"] == "Stratus"
                    and layer["coverage_percent"]
                    >= THERMAL_OVERCAST_COVERAGE_PERCENT
                ):
                    self.regime_detail = (
                        f"Overcast stratus {layer['coverage_percent']:.0f}%; "
                        "cloud thermals off."
                    )
                    return "terrain"

        # Judge the regime on whether any nearby cell holds working
        # cloud, not on a single sample under the glider. The sweep
        # refreshes cells continuously, so one point can disagree for a
        # tick, and acting on that wiped every candidate.
        working = 0
        nearest_m = None

        for cell in cloud_radar.fresh_cells():
            if self._cloud_signature(cell, weather, settings) is None:
                continue

            distance_m = cloud_radar.distance_m(
                cloud_radar.latitude,
                cloud_radar.longitude,
                cell["latitude"],
                cell["longitude"],
            )

            if distance_m > CLOUD_THERMAL_PLACEMENT_RADIUS_M:
                continue

            working += 1

            if nearest_m is None or distance_m < nearest_m:
                nearest_m = distance_m

        if not working:
            self.regime_detail = (
                "Radar shows no working cloud within "
                f"{CLOUD_THERMAL_PLACEMENT_RADIUS_M / 1000.0:.0f} km; "
                "using terrain."
            )
            return "terrain"

        above_m = cloud_radar.cloud_above(
            cloud_radar.latitude,
            cloud_radar.longitude,
            getattr(weather, "ground_msl_m", 0.0),
        )
        overhead = (
            f"base {above_m:.0f} m above ground"
            if above_m is not None
            else f"nearest {nearest_m / 1000.0:.1f} km"
        )
        self.regime_detail = (
            f"Working cloud in {working} radar cells; {overhead}."
        )
        return "cloud"

    def _select_cloud_candidates(
        self,
        aircraft_east,
        aircraft_north,
        altitude_msl_m,
        weather,
        settings,
        cloud_radar,
    ):
        """Seed thermals across the cloudy sky on their own fine grid.

        Placement deliberately ignores the radar grid. Deriving a core
        per radar cell put thermals on a 1.8 km lattice that was easy to
        fly between; here a 300 m world-fixed grid is jittered inside
        each square and kept only where the interpolated cloud field says
        there is cloud, so a cloud street or a big cumulus carries a
        cluster of cores rather than one or two.
        """
        # A revision counter, not a set of every cell key: building that
        # set each tick cost more than the check saved once the cache
        # held hundreds of cells.
        moved_m = (
            float("inf")
            if self._cloud_origin is None
            else math.hypot(
                aircraft_east - self._cloud_origin[0],
                aircraft_north - self._cloud_origin[1],
            )
        )
        stale = (
            cloud_radar.revision != self._cloud_revision
            and self._cloud_derive_seconds
            >= CLOUD_THERMAL_REDERIVE_INTERVAL_SECONDS
        )

        if (
            not stale
            and moved_m < CLOUD_THERMAL_REDERIVE_DISTANCE_M
            and self.candidates
        ):
            return

        self._cloud_revision = cloud_radar.revision
        self._cloud_derive_seconds = 0.0
        self._cloud_origin = (aircraft_east, aircraft_north)

        spacing = CLOUD_THERMAL_PLACEMENT_SPACING_M
        reach = int(math.ceil(CLOUD_THERMAL_PLACEMENT_RADIUS_M / spacing))
        center_x = int(round(aircraft_east / spacing))
        center_y = int(round(aircraft_north / spacing))
        ground_msl_m = getattr(weather, "ground_msl_m", 0.0)
        points = {}

        for x_index in range(center_x - reach, center_x + reach + 1):
            for y_index in range(center_y - reach, center_y + reach + 1):
                point = self._placement_point(
                    x_index,
                    y_index,
                    spacing,
                    weather,
                    settings,
                    cloud_radar,
                )

                if point is not None:
                    points[(x_index, y_index)] = point

        cloud_ids = self._assign_cloud_ids(points, spacing)
        cores = []

        for index, point in points.items():
            core = self._core_at_placement_point(
                point,
                cloud_ids[index],
                ground_msl_m,
                weather,
                settings,
                cloud_radar,
            )

            if core is not None:
                cores.append(core)

        cores.sort(
            key=lambda core: math.hypot(
                core["base_east_m"] - aircraft_east,
                core["base_north_m"] - aircraft_north,
            )
        )
        selected = []

        for core in cores:
            if len(selected) >= CLOUD_THERMAL_MAX_CORES:
                break

            if any(
                math.hypot(
                    core["base_east_m"] - chosen["base_east_m"],
                    core["base_north_m"] - chosen["base_north_m"],
                )
                < CLOUD_THERMAL_MINIMUM_SPACING_M
                for chosen in selected
            ):
                continue

            selected.append(core)

        self.candidates = self._retain_fading_candidates(
            self._carry_over_fade(selected),
            aircraft_east,
            aircraft_north,
        )

    def _placement_point(
        self,
        x_index,
        y_index,
        spacing,
        weather,
        settings,
        cloud_radar,
    ):
        key = f"cloud:{x_index}:{y_index}"
        jitter = spacing * CLOUD_THERMAL_PLACEMENT_JITTER
        east_m = (x_index * spacing) + (
            ((self._hash01(key, "east") * 2.0) - 1.0) * jitter
        )
        north_m = (y_index * spacing) + (
            ((self._hash01(key, "north") * 2.0) - 1.0) * jitter
        )
        latitude, longitude = self._to_world_coordinates(east_m, north_m)
        sample = cloud_radar.sample_at(latitude, longitude)

        if sample is None:
            return None

        signature = self._cloud_signature(sample, weather, settings)

        if signature is None:
            return None

        return {
            "key": key,
            "east_m": east_m,
            "north_m": north_m,
            "sample": sample,
            "signature": signature,
        }

    def _core_at_placement_point(
        self,
        point,
        cloud_id,
        ground_msl_m,
        weather,
        settings,
        cloud_radar,
    ):
        key = point["key"]
        east_m = point["east_m"]
        north_m = point["north_m"]
        sample = point["sample"]
        signature = point["signature"]

        # Whether a cumulus works follows its depth; a small one
        # is not a failed big one.
        workability = (
            0.55 + (0.45 * signature["depth_factor"])
        ) * signature["type_factor"]
        windward = self._windward_bias(
            east_m,
            north_m,
            weather,
            cloud_radar,
        )
        # The thermal starts on the ground upwind of the cloud base.
        drift_east_m, drift_north_m, _, _ = self._drift_offset(
            ground_msl_m,
            ground_msl_m + signature["base_agl_m"],
            weather,
        )
        shade = self._ground_shade(
            east_m - drift_east_m,
            north_m - drift_north_m,
            signature["base_agl_m"],
            weather,
            cloud_radar,
        )
        sun_weight = 1.0 - (CLOUD_SHADE_MAX_SUPPRESSION * shade)

        if (
            self._hash01(key, "works")
            > self._keep_chance(settings.cloud_thermal_coverage)
            * workability
            * windward
            * sun_weight
        ):
            return None

        candidate = self._make_cloud_candidate(
            key,
            sample,
            signature,
            east_m,
            north_m,
            ground_msl_m,
            signature["top_agl_m"],
            weather,
            settings,
        )
        candidate["cloud_id"] = cloud_id
        candidate["surface_heat_factor"] = sun_weight
        candidate["surface_heat_detail"] = (
            f"Cloud-marked thermal; ground shade {shade * 100:.0f}%, "
            f"windward weight {windward:.2f}"
        )
        self._refresh_cloud_lifecycle(candidate)
        return candidate

    def _keep_chance(self, coverage):
        """Chance to keep a grid point so cores cover `coverage` of a cloud.

        Zero coverage keeps nothing and full coverage keeps every point.
        """
        coverage = max(0.0, min(1.0, coverage))
        full = 1.0 - math.exp(-CLOUD_THERMAL_COVERAGE_RATE)

        return -math.log(1.0 - (coverage * full)) / CLOUD_THERMAL_COVERAGE_RATE

    # Cloud shadow, wind and lifecycle ------------------------------------

    def _cloud_motion(self, weather):
        """Velocity (east, north) m/s clouds are carried at."""
        if weather is None or not getattr(weather, "available", False):
            return 0.0, 0.0

        bearing = math.radians(
            (weather.wind_direction_degrees + 180.0) % 360.0
        )
        return (
            weather.wind_speed_mps * math.sin(bearing),
            weather.wind_speed_mps * math.cos(bearing),
        )

    def _cloud_opacity(self, sample):
        """How much of the sun a radar sample blocks, 0 to 1."""
        if sample is None:
            return 0.0

        depth_m = max(0.0, sample["top_msl_m"] - sample["base_msl_m"])
        return min(
            1.0,
            sample["cloud_ratio"] / CLOUD_THERMAL_FULL_CELL_COVER,
        ) * self._smoothstep(depth_m / CLOUD_SHADE_FULL_OPACITY_DEPTH_M)

    def _ground_shade(
        self,
        east_m,
        north_m,
        base_agl_m,
        weather,
        cloud_radar,
    ):
        """How cool the ground is from cloud shadow, 0 (warm) to 1.

        The shadow falls away from the sun, so the cloud that shades a
        point is toward the sun from it. Clouds move with the wind, so
        ground shaded a few minutes ago lies under where the cloud is
        now, upwind of it; it has not warmed up yet and counts less the
        longer ago it was shaded.
        """
        if (
            cloud_radar is None
            or not cloud_radar.available
            or base_agl_m is None
            or not getattr(weather, "solar_available", False)
            or weather.solar_elevation_degrees is None
            or weather.solar_azimuth_degrees is None
        ):
            return 0.0

        elevation = max(
            weather.solar_elevation_degrees,
            CLOUD_SHADE_MIN_ELEVATION_DEGREES,
        )
        offset_m = min(
            CLOUD_SHADE_MAX_OFFSET_M,
            base_agl_m / math.tan(math.radians(elevation)),
        )
        azimuth = math.radians(weather.solar_azimuth_degrees)
        cloud_east_m = east_m + (offset_m * math.sin(azimuth))
        cloud_north_m = north_m + (offset_m * math.cos(azimuth))
        wind_east, wind_north = self._cloud_motion(weather)
        shade = 0.0

        for index in range(CLOUD_SHADE_LAG_SAMPLES):
            seconds_ago = (
                CLOUD_SHADE_RECOVERY_SECONDS
                * index
                / CLOUD_SHADE_LAG_SAMPLES
            )
            remaining = 1.0 - (seconds_ago / CLOUD_SHADE_RECOVERY_SECONDS)
            latitude, longitude = self._to_world_coordinates(
                cloud_east_m + (wind_east * seconds_ago),
                cloud_north_m + (wind_north * seconds_ago),
            )
            shade = max(
                shade,
                remaining
                * self._cloud_opacity(
                    cloud_radar.sample_at(latitude, longitude)
                ),
            )

        return shade

    def _windward_bias(self, east_m, north_m, weather, cloud_radar):
        """Weight above 1 at a cloud's windward edge, below 1 at its lee.

        Zero in light wind: thermals tilt downwind, so only in a strong
        wind do those under the upwind edge feed the cloud.
        """
        if weather is None or not getattr(weather, "available", False):
            return 1.0

        strength = self._smoothstep(
            (weather.wind_speed_mps - CLOUD_WINDWARD_MIN_WIND_MPS)
            / (CLOUD_WINDWARD_FULL_WIND_MPS - CLOUD_WINDWARD_MIN_WIND_MPS)
        )

        if strength <= 0.0:
            return 1.0

        wind_east, wind_north = self._cloud_motion(weather)
        speed = math.hypot(wind_east, wind_north)

        if speed <= 0.0:
            return 1.0

        step_east = wind_east / speed * CLOUD_WINDWARD_PROBE_DISTANCE_M
        step_north = wind_north / speed * CLOUD_WINDWARD_PROBE_DISTANCE_M
        covers = []

        for sign in (1.0, -1.0):
            latitude, longitude = self._to_world_coordinates(
                east_m + (sign * step_east),
                north_m + (sign * step_north),
            )
            sample = cloud_radar.sample_at(latitude, longitude)
            covers.append(
                0.0
                if sample is None
                else min(
                    1.0,
                    sample["cloud_ratio"] / CLOUD_THERMAL_FULL_CELL_COVER,
                )
            )

        downwind, upwind = covers
        return 1.0 + (CLOUD_WINDWARD_BIAS * strength * (downwind - upwind))

    def _assign_cloud_ids(self, points, spacing):
        """Group connected cloud points into clouds that keep their identity.

        Radar carries no cloud identity. Points are grouped by
        adjacency, and a group inherits the id of the earlier cloud that
        occupied most of the same cells in the wind-carried frame.
        """
        now = self.lifecycle_elapsed_seconds
        seen = set()
        groups = []

        for start in points:
            if start in seen:
                continue

            seen.add(start)
            group = []
            pending = [start]

            while pending:
                index = pending.pop()
                group.append(index)

                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        neighbour = (index[0] + dx, index[1] + dy)

                        if neighbour in points and neighbour not in seen:
                            seen.add(neighbour)
                            pending.append(neighbour)

            groups.append(group)

        groups.sort(key=len, reverse=True)
        assigned = {}
        claimed = set()
        cell_of = {}

        for group in groups:
            votes = {}

            for index in group:
                point = points[index]
                cell = (
                    round((point["east_m"] - self._advect_east_m) / spacing),
                    round(
                        (point["north_m"] - self._advect_north_m) / spacing
                    ),
                )
                cell_of[index] = cell
                entry = self._cloud_cells.get(cell)

                if entry is not None and entry[0] not in claimed:
                    votes[entry[0]] = votes.get(entry[0], 0) + 1

            if votes:
                cloud_id = max(votes, key=votes.get)
            else:
                cloud_id = self._next_cloud_id
                self._next_cloud_id += 1
                self._cloud_offsets[cloud_id] = self._hash01(
                    str(cloud_id),
                    "cloud-life",
                ) * (
                    CLOUD_LIFECYCLE_GROW_SECONDS
                    + CLOUD_LIFECYCLE_MATURE_SECONDS
                    + CLOUD_LIFECYCLE_DECAY_SECONDS
                    + CLOUD_LIFECYCLE_DORMANT_SECONDS
                )

            claimed.add(cloud_id)

            for index in group:
                assigned[index] = cloud_id
                self._cloud_cells[cell_of[index]] = (cloud_id, now)

        self._cloud_cells = {
            cell: entry
            for cell, entry in self._cloud_cells.items()
            if now - entry[1] <= CLOUD_SHADE_RECOVERY_SECONDS
        }
        return assigned

    def _refresh_cloud_lifecycle(self, candidate):
        """Set a cloud thermal's state from its cloud's lifecycle.

        The cloud sets the level; each thermal pulses a little below it.
        """
        offset = self._cloud_offsets.get(candidate.get("cloud_id"), 0.0)
        phase, level, seconds = self._cycle_state(
            self.lifecycle_elapsed_seconds + offset,
            CLOUD_LIFECYCLE_GROW_SECONDS,
            CLOUD_LIFECYCLE_MATURE_SECONDS,
            CLOUD_LIFECYCLE_DECAY_SECONDS,
            CLOUD_LIFECYCLE_DORMANT_SECONDS,
        )
        level = CLOUD_LIFECYCLE_DORMANT_FLOOR + (
            (1.0 - CLOUD_LIFECYCLE_DORMANT_FLOOR) * level
        )
        _, pulse, _ = self._lifecycle_for_key(candidate["key"])
        candidate["lifecycle_phase"] = phase
        candidate["lifecycle_seconds"] = seconds
        candidate["lifecycle_factor"] = level * (
            1.0 - (CLOUD_LIFECYCLE_PULSE_DEPTH * (1.0 - pulse))
        )

    def _cloud_layer(self, cell, weather):
        """Which reported cloud layer this radar cell belongs to.

        RADR gives position and geometry but no type; the weather API
        gives type but no position. Matching a cell to the layer whose
        altitude band it overlaps gives both, so a stratus deck can be
        refused without also refusing cumulus sitting under cirrus.
        """
        layers = getattr(weather, "cloud_layers", None) or []
        best_layer = None
        best_overlap_m = 0.0

        for layer in layers:
            base_msl_m = layer.get("base_msl_m")
            top_msl_m = layer.get("top_msl_m")

            if base_msl_m is None or top_msl_m is None:
                continue

            overlap_m = min(
                cell["top_msl_m"],
                top_msl_m + CLOUD_THERMAL_LAYER_MATCH_MARGIN_M,
            ) - max(
                cell["base_msl_m"],
                base_msl_m - CLOUD_THERMAL_LAYER_MATCH_MARGIN_M,
            )

            if overlap_m > best_overlap_m:
                best_layer = layer
                best_overlap_m = overlap_m

        return best_layer

    def _cloud_type_factor(
        self,
        cloud_type,
        layer,
        base_agl_m,
        depth_m,
        storm,
    ):
        """What a cloud of this reported type is worth as a thermal source.

        A weight rather than a veto. X-Plane has no stratocumulus, so
        broken low convective cloud is reported as stratus; refusing it
        outright left nothing to work under on days that do have lift.
        Flat, low or overcast stratus is still worth nothing.
        """
        if storm or cloud_type == "Cumulus":
            return 1.0

        if cloud_type != "Stratus":
            return CLOUD_THERMAL_TYPE_FACTOR_UNCLASSIFIED

        if (
            base_agl_m < CLOUD_THERMAL_STRATUS_MIN_BASE_AGL_M
            or depth_m < CLOUD_THERMAL_STRATUS_MIN_DEPTH_M
        ):
            return 0.0

        coverage_percent = (layer or {}).get("coverage_percent", 100.0)
        span = (
            THERMAL_OVERCAST_COVERAGE_PERCENT
            - CLOUD_THERMAL_STRATUS_SCATTERED_COVERAGE_PERCENT
        )
        closing = (
            coverage_percent
            - CLOUD_THERMAL_STRATUS_SCATTERED_COVERAGE_PERCENT
        ) / max(span, 1e-6)

        return CLOUD_THERMAL_TYPE_FACTOR_STRATUS_MAX * (
            1.0 - max(0.0, min(1.0, closing))
        )

    def _cloud_top_agl_m(self, cell, layer, base_agl_m, ground_msl_m):
        """Where the cloud ends: the radar cell's own top, else the
        matched layer's top, else just above its base."""
        for top_msl_m in (
            cell["top_msl_m"],
            (layer or {}).get("top_msl_m"),
        ):
            if top_msl_m is not None and top_msl_m - ground_msl_m > base_agl_m:
                return top_msl_m - ground_msl_m

        return base_agl_m + 100.0

    def _cloud_base_factor(self, base_agl_m, weather):
        """How well surface heating can feed a cloud with this base.

        Zero for a base too high to be reached from the ground. Below
        that, lift weakens (never to zero) as the base rises above what
        the surface temperature and dewpoint allow.
        """
        if base_agl_m >= CLOUD_THERMAL_BASE_NONE_AGL_M:
            return 0.0

        factor = 1.0 - self._smoothstep(
            (base_agl_m - CLOUD_THERMAL_BASE_FULL_AGL_M)
            / (CLOUD_THERMAL_BASE_NONE_AGL_M - CLOUD_THERMAL_BASE_FULL_AGL_M)
        )

        if getattr(weather, "available", False):
            expected_agl_m = 125.0 * max(
                0.0,
                weather.temperature_c - weather.dewpoint_c,
            )
            excess_m = base_agl_m - expected_agl_m - CLOUD_THERMAL_LCL_MARGIN_M
            factor *= 1.0 - (
                (1.0 - CLOUD_THERMAL_LCL_MIN_FACTOR)
                * self._smoothstep(excess_m / CLOUD_THERMAL_LCL_FADE_M)
            )

        return factor

    def _cloud_signature(self, cell, weather, settings=None):
        return self._assess_cloud(cell, weather, settings)[0]

    def assess_overhead_cloud(self, cloud_radar, weather, settings):
        """Plain-language verdict on the cloud over the glider.

        Returns None without cloud overhead, else (works, reason).
        """
        if cloud_radar is None or not cloud_radar.available:
            return None

        sample = cloud_radar.sample_at(
            cloud_radar.latitude,
            cloud_radar.longitude,
        )

        if sample is None or sample["cloud_ratio"] < CLOUD_THERMAL_MIN_COVER:
            return None

        signature, reason = self._assess_cloud(sample, weather, settings)
        return signature is not None, reason

    def _assess_cloud(self, cell, weather, settings=None):
        """Is this radar cell a cloud that raises thermals?

        Returns (signature, reason); reason says why not, for the panel.

        Type decides first where it is known: cirrus raises nothing, and
        stratus counts only where it looks convective rather than flat or
        overcast. Where no reported layer matches the cell the shape
        still has to do the work, because the layer list describes the
        region and can disagree with what the radar sees here.
        """
        layer = self._cloud_layer(cell, weather)
        cloud_type = layer.get("type") if layer else None

        if cloud_type == "Cirrus":
            return None, "High cirrus cloud does not raise thermals."

        storm = cloud_type == "Cumulonimbus"

        if storm and (
            settings is not None
            and not settings.cloud_thermal_storms_enabled
        ):
            return None, "Thunderstorm lift is switched off."

        if (
            not storm
            and cell["precipitation_ratio"]
            > CLOUD_THERMAL_MAX_PRECIPITATION
        ):
            return None, "It is raining from this cloud."

        cover = cell["cloud_ratio"]

        if cover < CLOUD_THERMAL_MIN_COVER:
            return None, "Cloud patch is too small."

        if cover > CLOUD_THERMAL_MAX_COVER:
            return None, "Sky is closed up; no sun reaches the ground."

        ground_msl_m = getattr(weather, "ground_msl_m", 0.0)
        base_agl_m = cell["base_msl_m"] - ground_msl_m

        if base_agl_m < CLOUD_THERMAL_MIN_BASE_AGL_M:
            return None, "Cloud base is too low (fog or low stratus)."

        base_factor = self._cloud_base_factor(base_agl_m, weather)

        if base_factor <= 0.0:
            return None, "Cloud base is too high for surface heat."

        top_agl_m = self._cloud_top_agl_m(
            cell,
            layer,
            base_agl_m,
            ground_msl_m,
        )
        depth_m = top_agl_m - base_agl_m
        maximum_depth_m = (
            CLOUD_THERMAL_STORM_MAX_DEPTH_M
            if storm
            else CLOUD_THERMAL_MAX_DEPTH_M
        )

        if depth_m < CLOUD_THERMAL_MIN_DEPTH_M:
            return None, "Cloud is flat: no vertical growth, no thermal."

        if depth_m > maximum_depth_m:
            return None, "Cloud is a deep layer, not a thermal cloud."

        # Cover is the share of the radar cell the cloud fills, so it
        # measures cloud size, not how good the cloud is. Vertical
        # development decides whether a cumulus works; size decides how
        # big its thermal is.
        type_factor = self._cloud_type_factor(
            cloud_type,
            layer,
            base_agl_m,
            depth_m,
            storm,
        )

        if type_factor <= 0.0:
            return None, "Flat layer cloud: no thermal under it."

        depth_factor = min(1.0, depth_m / CLOUD_THERMAL_STRONG_DEPTH_M)
        size_factor = min(1.0, cover / CLOUD_THERMAL_FULL_CELL_COVER)

        signature = {
            "base_agl_m": base_agl_m,
            "base_factor": base_factor,
            "top_agl_m": top_agl_m,
            "depth_m": depth_m,
            "size_factor": size_factor,
            "depth_factor": depth_factor,
            "storm": storm,
            "type_factor": type_factor,
            "cloud_type": cloud_type or "unclassified",
            "quality": (0.75 * depth_factor) + (0.25 * size_factor),
        }
        return signature, None

    def _make_cloud_candidate(
        self,
        key,
        sample,
        signature,
        cloud_east_m,
        cloud_north_m,
        ground_msl_m,
        ceiling_agl_m,
        weather,
        settings,
    ):
        # The thermal is visible as cloud from the cloud base, so the
        # root sits upwind of the base by the drift the air gathers on
        # the way up to it.
        drift_east_m, drift_north_m, _, _ = self._drift_offset(
            ground_msl_m,
            ground_msl_m + signature["base_agl_m"],
            weather,
        )
        base_east_m = cloud_east_m - drift_east_m
        base_north_m = cloud_north_m - drift_north_m

        vigour = CLOUD_THERMAL_MIN_VIGOUR + (
            CLOUD_THERMAL_MAX_VIGOUR - CLOUD_THERMAL_MIN_VIGOUR
        ) * (
            (0.65 * signature["quality"])
            + (0.35 * self._hash01(key, "vigour"))
        )

        vigour *= 0.6 + (0.4 * signature["type_factor"])
        vigour *= signature["base_factor"]

        if signature["storm"]:
            vigour *= CLOUD_THERMAL_STORM_VIGOUR_FACTOR
        phase, factor, seconds = self._lifecycle_for_key(key)
        geometry = self._cloud_geometry(
            signature["size_factor"],
            self._hash01(key, "radius"),
            signature["storm"],
        )
        latitude, longitude = self._to_world_coordinates(
            base_east_m,
            base_north_m,
        )

        return {
            "key": key,
            "cloud_sourced": True,
            "edge_fade_fraction": CLOUD_THERMAL_CORE_EDGE_FADE_FRACTION,
            "cloud_cover": sample["cloud_ratio"],
            "cloud_type": signature["cloud_type"],
            "storm": signature["storm"],
            "sink_strength_fraction": (
                CLOUD_THERMAL_STORM_SINK_FRACTION
                if signature["storm"]
                else None
            ),
            "cloud_depth_m": signature["depth_m"],
            "cloud_base_agl_m": signature["base_agl_m"],
            "cloud_base_factor": signature["base_factor"],
            "in_cloud_lift_factor": 1.0,
            "vigour": vigour,
            "base_latitude": latitude,
            "base_longitude": longitude,
            "base_east_m": base_east_m,
            "base_north_m": base_north_m,
            "base_relative_east_m": 0.0,
            "base_relative_north_m": 0.0,
            "base_distance_m": 0.0,
            "latitude": latitude,
            "longitude": longitude,
            "relative_east_m": 0.0,
            "relative_north_m": 0.0,
            "distance_m": 0.0,
            "drift_east_m": 0.0,
            "drift_north_m": 0.0,
            "drift_distance_m": 0.0,
            "thermal_height_agl_m": None,
            "status": "Eligible",
            "fade_factor": 0.0,
            "fading": False,
            "lifecycle_phase": phase,
            "lifecycle_factor": factor,
            "lifecycle_seconds": seconds,
            "base_core_radius_m": geometry["core_radius_m"],
            "base_sink_ring_inner_radius_m": geometry[
                "sink_ring_inner_radius_m"
            ],
            "base_sink_ring_outer_radius_m": geometry[
                "sink_ring_outer_radius_m"
            ],
            "base_core_radius_target_m": geometry["core_radius_m"],
            "base_sink_ring_inner_target_m": geometry[
                "sink_ring_inner_radius_m"
            ],
            "base_sink_ring_outer_target_m": geometry[
                "sink_ring_outer_radius_m"
            ],
            "core_radius_m": geometry["core_radius_m"],
            "sink_ring_inner_radius_m": geometry[
                "sink_ring_inner_radius_m"
            ],
            "sink_ring_outer_radius_m": geometry[
                "sink_ring_outer_radius_m"
            ],
            "max_height_agl_m": ceiling_agl_m,
            "max_height_target_agl_m": ceiling_agl_m,
            "bell_lift_factor": 0.0,
            "sink_ring_factor": 0.0,
            "shape_intensity": 0.0,
            "placement_quality": (
                vigour * settings.cloud_thermal_strength_multiplier
            ),
            "placement_quality_target": (
                vigour * settings.cloud_thermal_strength_multiplier
            ),
            "placement_detail": (
                f"{signature['cloud_type']} core: "
                f"cover {sample['cloud_ratio'] * 100:.0f}%, "
                f"depth {signature['depth_m']:.0f} m, base "
                f"{signature['base_agl_m']:.0f} m AGL, top "
                f"{ceiling_agl_m:.0f} m AGL, vigour {vigour:.2f}"
            ),
            "surface_heat_factor": 1.0,
            "surface_heat_detail": "Cloud-marked thermal",
            "terrain_elevation_msl_m": ground_msl_m,
        }

    def _cloud_geometry(self, size_factor, variation, storm=False):
        """Core geometry for a cloud-marked thermal.

        Sized to the cloud above it, so a small cumulus gives a small
        core rather than none, with per-core variation so neighbours are
        not identical discs. `_geometry_at_height` widens it further
        towards cloud base.
        """
        span = (
            CLOUD_THERMAL_CORE_RADIUS_MAX_M
            - CLOUD_THERMAL_CORE_RADIUS_MIN_M
        )
        core_radius_m = CLOUD_THERMAL_CORE_RADIUS_MIN_M + span * (
            (0.75 * size_factor) + (0.25 * variation)
        )

        return {
            "core_radius_m": core_radius_m,
            "sink_ring_inner_radius_m": (
                core_radius_m
                * CLOUD_THERMAL_SINK_RING_INNER_MULTIPLIER
            ),
            "sink_ring_outer_radius_m": (
                core_radius_m
                * (
                    CLOUD_THERMAL_STORM_SINK_RING_OUTER_MULTIPLIER
                    if storm
                    else CLOUD_THERMAL_SINK_RING_OUTER_MULTIPLIER
                )
            ),
        }

    def _hash01(self, key, salt):
        digest = hashlib.sha256(
            f"updraft-cloud-thermal-v1:{salt}:{key}".encode()
        ).digest()
        return int.from_bytes(digest[:8], "big") / 0xFFFFFFFFFFFFFFFF

    def _make_candidate(
        self,
        cell,
        quality,
        detail,
        aircraft_east,
        aircraft_north,
        ceiling_agl_m=THERMAL_MAX_HEIGHT_AGL_M,
    ):
        relative_east = cell["east_m"] - aircraft_east
        relative_north = cell["north_m"] - aircraft_north
        phase, factor, seconds = self._lifecycle_for_key(cell["key"])
        geometry = self._geometry_for_key(cell["key"])
        surface_factor, surface_detail = self._microclimate_heat_factor(
            cell["east_m"],
            cell["north_m"],
            None,
        )

        return {
            "key": cell["key"],
            "base_latitude": cell["latitude"],
            "base_longitude": cell["longitude"],
            "base_east_m": cell["east_m"],
            "base_north_m": cell["north_m"],
            "base_relative_east_m": relative_east,
            "base_relative_north_m": relative_north,
            "base_distance_m": math.hypot(
                relative_east,
                relative_north,
            ),
            "latitude": cell["latitude"],
            "longitude": cell["longitude"],
            "relative_east_m": relative_east,
            "relative_north_m": relative_north,
            "distance_m": math.hypot(relative_east, relative_north),
            "drift_east_m": 0.0,
            "drift_north_m": 0.0,
            "drift_distance_m": 0.0,
            "thermal_height_agl_m": None,
            "status": "Eligible",
            "fade_factor": 0.0,
            "fading": False,
            "lifecycle_phase": phase,
            "lifecycle_factor": factor,
            "lifecycle_seconds": seconds,
            "base_core_radius_m": geometry["core_radius_m"],
            "base_sink_ring_inner_radius_m": geometry[
                "sink_ring_inner_radius_m"
            ],
            "base_sink_ring_outer_radius_m": geometry[
                "sink_ring_outer_radius_m"
            ],
            "base_core_radius_target_m": geometry["core_radius_m"],
            "base_sink_ring_inner_target_m": geometry[
                "sink_ring_inner_radius_m"
            ],
            "base_sink_ring_outer_target_m": geometry[
                "sink_ring_outer_radius_m"
            ],
            "core_radius_m": geometry["core_radius_m"],
            "sink_ring_inner_radius_m": geometry[
                "sink_ring_inner_radius_m"
            ],
            "sink_ring_outer_radius_m": geometry[
                "sink_ring_outer_radius_m"
            ],
            "max_height_agl_m": ceiling_agl_m,
            "max_height_target_agl_m": ceiling_agl_m,
            "bell_lift_factor": 0.0,
            "sink_ring_factor": 0.0,
            "shape_intensity": 0.0,
            "placement_quality": quality,
            "placement_quality_target": quality,
            "placement_detail": detail,
            "surface_heat_factor": surface_factor,
            "surface_heat_detail": surface_detail,
            "terrain_elevation_msl_m": cell["sample"][
                "elevation_msl_m"
            ],
        }

    def _geometry_for_key(self, key):
        digest = hashlib.sha256(
            f"updraft-thermal-geometry-v1:{key}".encode()
        ).digest()
        fraction = int.from_bytes(
            digest[:8],
            "big",
        ) / 0xFFFFFFFFFFFFFFFF
        core_radius_m = (
            THERMAL_CORE_RADIUS_MIN_M
            + (
                THERMAL_CORE_RADIUS_MAX_M
                - THERMAL_CORE_RADIUS_MIN_M
            )
            * fraction
        )

        return {
            "core_radius_m": core_radius_m,
            "sink_ring_inner_radius_m": (
                core_radius_m
                * THERMAL_SINK_RING_INNER_RADIUS_MULTIPLIER
            ),
            "sink_ring_outer_radius_m": (
                core_radius_m
                * THERMAL_SINK_RING_OUTER_RADIUS_MULTIPLIER
            ),
        }

    def _placement_quality(self, cell, weather, settings):
        surface_factor, surface_detail = self._microclimate_heat_factor(
            cell["east_m"],
            cell["north_m"],
            weather,
        )

        if not settings.thermal_placement_bias_enabled:
            return (
                surface_factor,
                f"Bias disabled; {surface_detail}",
            )

        if (
            not weather.solar_available
            or weather.solar_azimuth_degrees is None
            or weather.solar_elevation_degrees is None
        ):
            return (
                surface_factor,
                f"Solar geometry unavailable; {surface_detail}",
            )

        elevation = math.radians(weather.solar_elevation_degrees)
        azimuth = math.radians(weather.solar_azimuth_degrees)
        sun_east = math.cos(elevation) * math.sin(azimuth)
        sun_north = math.cos(elevation) * math.cos(azimuth)
        sun_up = math.sin(elevation)
        east = cell["sample"]["normal_x"]
        north = -cell["sample"]["normal_z"]
        up = cell["sample"]["normal_y"]
        magnitude = math.sqrt(
            (east ** 2) + (north ** 2) + (up ** 2)
        )

        if magnitude < 0.000001:
            return (
                surface_factor,
                f"Invalid terrain normal; {surface_detail}",
            )

        east /= magnitude
        north /= magnitude
        up /= magnitude
        exposure = max(
            0.0,
            min(
                2.0,
                max(
                    0.0,
                    (
                        east * sun_east
                        + north * sun_north
                        + up * sun_up
                    ),
                )
                / max(sun_up, 0.000001),
            ),
        )
        slope_quality = max(
            self.PLACEMENT_QUALITY_MINIMUM,
            min(
                self.PLACEMENT_QUALITY_MAXIMUM,
                1.0
                + self.PLACEMENT_SLOPE_EFFECT
                * (exposure - 1.0),
            ),
        )
        quality = max(
            self.PLACEMENT_QUALITY_MINIMUM,
            min(
                self.PLACEMENT_QUALITY_MAXIMUM,
                slope_quality * surface_factor,
            ),
        )
        slope = math.degrees(
            math.acos(max(-1.0, min(1.0, up)))
        )

        return (
            quality,
            f"Opportunity score {quality:.2f}; "
            f"slope {slope:.0f} deg; "
            f"solar exposure {exposure:.2f}x; "
            f"{surface_detail}",
        )

    def _microclimate_heat_factor(self, east_m, north_m, weather):
        fine = self._value_noise(
            east_m,
            north_m,
            THERMAL_MICROCLIMATE_FINE_SCALE_M,
            "fine",
        )
        mid = self._value_noise(
            east_m,
            north_m,
            THERMAL_MICROCLIMATE_MID_SCALE_M,
            "mid",
        )
        coarse = self._value_noise(
            east_m,
            north_m,
            THERMAL_MICROCLIMATE_COARSE_SCALE_M,
            "coarse",
        )

        fine_weight = THERMAL_MICROCLIMATE_FINE_WEIGHT

        if weather is not None and weather.available:
            wind_speed_mps = max(0.0, weather.wind_speed_mps)
            fine_weight /= (
                1.0
                + (
                    wind_speed_mps
                    / THERMAL_MICROCLIMATE_FINE_WIND_REDUCTION_MPS
                )
                ** 2
            )

        contribution_fine = fine * fine_weight
        contribution_mid = mid * THERMAL_MICROCLIMATE_MID_WEIGHT
        contribution_coarse = coarse * THERMAL_MICROCLIMATE_COARSE_WEIGHT
        factor = max(
            THERMAL_MICROCLIMATE_MIN_FACTOR,
            min(
                THERMAL_MICROCLIMATE_MAX_FACTOR,
                1.0
                + contribution_fine
                + contribution_mid
                + contribution_coarse,
            ),
        )

        return (
            factor,
            f"procedural ground heating {factor:.2f}x "
            f"(fine {contribution_fine:+.2f}, "
            f"mid {contribution_mid:+.2f}, "
            f"coarse {contribution_coarse:+.2f})",
        )

    def _value_noise(self, east_m, north_m, scale_m, field_name):
        scaled_east = east_m / scale_m
        scaled_north = north_m / scale_m
        base_east = math.floor(scaled_east)
        base_north = math.floor(scaled_north)
        fraction_east = scaled_east - base_east
        fraction_north = scaled_north - base_north
        blend_east = self._smoothstep(fraction_east)
        blend_north = self._smoothstep(fraction_north)

        southwest = self._noise_corner(
            base_east,
            base_north,
            scale_m,
            field_name,
        )
        southeast = self._noise_corner(
            base_east + 1,
            base_north,
            scale_m,
            field_name,
        )
        northwest = self._noise_corner(
            base_east,
            base_north + 1,
            scale_m,
            field_name,
        )
        northeast = self._noise_corner(
            base_east + 1,
            base_north + 1,
            scale_m,
            field_name,
        )

        south = southwest + (southeast - southwest) * blend_east
        north = northwest + (northeast - northwest) * blend_east
        return south + (north - south) * blend_north

    def _noise_corner(
        self,
        east_index,
        north_index,
        scale_m,
        field_name,
    ):
        digest = hashlib.sha256(
            (
                "updraft-microclimate-v1:"
                f"{field_name}:{scale_m:.0f}:"
                f"{east_index}:{north_index}"
            ).encode()
        ).digest()
        fraction = int.from_bytes(
            digest[:8],
            "big",
        ) / 0xFFFFFFFFFFFFFFFF
        return (fraction * 2.0) - 1.0

    @staticmethod
    def _move_toward(current, target, elapsed_seconds, transition_seconds):
        """Move ``current`` toward ``target`` at a fixed rate (linear)."""
        step = max(0.0, elapsed_seconds) / max(
            0.001, transition_seconds
        )
        delta = target - current

        if delta > step:
            return current + step

        if delta < -step:
            return current - step

        return target

    @staticmethod
    def _ease_toward_value(current, target, elapsed_seconds, transition_seconds):
        """Move a measured quantity (metres) exponentially to target."""
        alpha = 1.0 - math.exp(
            -max(0.0, elapsed_seconds)
            / max(0.001, transition_seconds)
        )
        return current + (target - current) * alpha

    def _apply_environment_gate(self, weather, settings, elapsed_seconds=0.0):
        """Apply the weather verdict without flashing every thermal.

        The verdict itself is unchanged (see `_automatic_rejection`,
        the sky factor and the heating factor), but it no longer
        reaches the candidates in one tick. A rejection must persist
        for THERMAL_ENVIRONMENT_CONFIRM_SECONDS (keyed on the reason,
        like the wave gate) before it is confirmed, and the shared
        environment factor then eases toward zero over
        THERMAL_ENVIRONMENT_FADE_SECONDS; the status only reads
        "Rejected" once the factor has reached zero, by which point
        the force, the heat map and the datarefs already read ~0 and
        nothing vanishes in a step. Reopening is immediate as a
        verdict but eases back the same way. The first tick snaps to
        the verdict: there is nothing visible to protect yet.
        """
        status = None
        sky_factor = 1.0
        heating_factor = 1.0

        if settings.thermal_gate_mode == "manual_only":
            status = "Rejected: manual only"
        elif settings.thermal_gate_mode == "automatic":
            status = self._automatic_rejection(weather, settings)

            if status is None:
                sky_factor = self._sky_factor(weather)

                if sky_factor <= 0.0:
                    status = "Rejected: overcast sky"

                heating_factor = self._heating_factor(weather)

        proposed_factor = (
            0.0 if status is not None else sky_factor * heating_factor
        )

        if self._environment_factor_value is None:
            self._environment_factor_value = proposed_factor
            self._environment_rejected = status is not None
            self._environment_rejected_status = status
        elif status is None:
            self._environment_rejected = False
            self._environment_rejected_status = None
            self._environment_close_reason = None
            self._environment_close_seconds = 0.0
            self._environment_factor_value = self._move_toward(
                self._environment_factor_value,
                proposed_factor,
                elapsed_seconds,
                THERMAL_ENVIRONMENT_FADE_SECONDS,
            )
        elif self._environment_rejected:
            self._environment_rejected_status = status
            self._environment_factor_value = self._move_toward(
                self._environment_factor_value,
                0.0,
                elapsed_seconds,
                THERMAL_ENVIRONMENT_FADE_SECONDS,
            )
        else:
            # Unconfirmed rejection: hold the last factor while the
            # reason persists, keyed on the reason text (the texts are
            # fixed strings carrying no values, unlike wave messages).
            if self._environment_close_reason == status:
                self._environment_close_seconds += max(
                    0.0, elapsed_seconds
                )
            else:
                self._environment_close_reason = status
                self._environment_close_seconds = 0.0

            if (
                self._environment_close_seconds
                >= THERMAL_ENVIRONMENT_CONFIRM_SECONDS
            ):
                self._environment_rejected = True
                self._environment_rejected_status = status
                self._environment_close_reason = None
                self._environment_close_seconds = 0.0
                self._environment_factor_value = self._move_toward(
                    self._environment_factor_value,
                    0.0,
                    elapsed_seconds,
                    THERMAL_ENVIRONMENT_FADE_SECONDS,
                )

        factor = self._environment_factor_value

        if (
            self._environment_rejected
            and factor <= 0.0
            and self._environment_rejected_status is not None
        ):
            label = self._environment_rejected_status
        else:
            label = "Eligible"

        for candidate in self.candidates:
            candidate["status"] = label
            candidate["environment_factor"] = factor

    def _heating_factor(self, weather):
        """Thermal strength left after sun height and ground temperature.

        Sun: zero at the minimum elevation, full at the full elevation.
        Temperature: full when warm, a floor when cold; the surface
        value is the temperature at the aircraft brought down to the
        ground with the standard lapse rate.
        """
        elevation = weather.solar_elevation_degrees
        if elevation is None:
            return 1.0

        sun_factor = self._smoothstep(
            (elevation - THERMAL_MIN_SUN_ELEVATION_DEGREES)
            / (
                THERMAL_SUN_FULL_ELEVATION_DEGREES
                - THERMAL_MIN_SUN_ELEVATION_DEGREES
            )
        )
        warmth = self._smoothstep(
            (weather.surface_temperature_c - THERMAL_TEMPERATURE_NONE_C)
            / (THERMAL_TEMPERATURE_FULL_C - THERMAL_TEMPERATURE_NONE_C)
        )
        temperature_factor = THERMAL_TEMPERATURE_MIN_FACTOR + (
            (1.0 - THERMAL_TEMPERATURE_MIN_FACTOR) * warmth
        )

        return sun_factor * temperature_factor

    def _sky_factor(self, weather):
        """Thermal strength left after cloud cover shades the ground.

        Layers multiply their transmitted light; cirrus blocks little.
        Full strength down to half the light, none at 15%.
        """
        transmission = 1.0

        for cloud in weather.cloud_layers:
            blocking = (
                THERMAL_SKY_CIRRUS_BLOCKING
                if cloud["type"] == "Cirrus"
                else 1.0
            )
            transmission *= 1.0 - (
                min(1.0, cloud["coverage_percent"] / 100.0) * blocking
            )

        return self._smoothstep(
            (transmission - THERMAL_SKY_BLOCKED_TRANSMISSION)
            / (THERMAL_SKY_FULL_TRANSMISSION - THERMAL_SKY_BLOCKED_TRANSMISSION)
        )

    def _automatic_rejection(self, weather, settings):
        if not weather.available:
            return "Rejected: weather unavailable"
        if not weather.solar_available:
            return "Rejected: solar data unavailable"
        if (
            weather.solar_elevation_degrees
            < THERMAL_MIN_SUN_ELEVATION_DEGREES
        ):
            return "Rejected: sun below thermal threshold"
        if (
            weather.precipitation_on_aircraft_ratio
            > CLOUD_THERMAL_MAX_PRECIPITATION
        ):
            return "Rejected: precipitation"

        for cloud in weather.cloud_layers:
            if (
                cloud["type"] == "Cumulonimbus"
                and cloud["coverage_percent"] > 0.0
                and not settings.cloud_thermal_storms_enabled
            ):
                return "Rejected: cumulonimbus"
            if (
                cloud["type"] == "Stratus"
                and cloud["coverage_percent"]
                >= THERMAL_OVERCAST_COVERAGE_PERCENT
            ):
                return "Rejected: overcast"

        return None

    def _update_drifted_positions(
        self,
        aircraft_east,
        aircraft_north,
        altitude_msl_m,
        weather,
        settings,
        elapsed_seconds=0.0,
    ):
        ceiling_agl_m = self._calculate_thermal_ceiling_agl(weather)

        for candidate in self.candidates:
            if candidate.get("cloud_sourced", False):
                self._refresh_cloud_lifecycle(candidate)

            # Ease the applied placement quality toward the latest
            # measurement (shade refresh, cloud re-derive) so a radar
            # sample arriving or expiring cannot step the strength.
            candidate["placement_quality"] = self._move_toward(
                float(candidate.get("placement_quality", 1.0)),
                float(
                    candidate.get(
                        "placement_quality_target",
                        candidate.get("placement_quality", 1.0),
                    )
                ),
                elapsed_seconds,
                THERMAL_PLACEMENT_TRANSITION_SECONDS,
            )

            # A cloud-marked thermal tops out at the top of its own
            # cloud, which the radar measured per cell; the region-wide
            # estimate must not overwrite it. For terrain thermals the
            # region-wide ceiling is the target instead. Either way the
            # applied radii and top ease toward their targets, so a
            # re-measurement cannot shrink the core past the glider or
            # drop the top below it in one tick.
            if not candidate.get("cloud_sourced", False):
                candidate["max_height_target_agl_m"] = ceiling_agl_m

            for actual_key, target_key in (
                ("base_core_radius_m", "base_core_radius_target_m"),
                (
                    "base_sink_ring_inner_radius_m",
                    "base_sink_ring_inner_target_m",
                ),
                (
                    "base_sink_ring_outer_radius_m",
                    "base_sink_ring_outer_target_m",
                ),
                ("max_height_agl_m", "max_height_target_agl_m"),
            ):
                if actual_key in candidate:
                    candidate[actual_key] = self._ease_toward_value(
                        float(candidate[actual_key]),
                        float(candidate.get(target_key, candidate[actual_key])),
                        elapsed_seconds,
                        THERMAL_GEOMETRY_TRANSITION_SECONDS,
                    )

            drift_east, drift_north, distance, height = (
                self._drift_offset(
                    candidate["terrain_elevation_msl_m"],
                    altitude_msl_m,
                    weather,
                )
            )

            base_lat_rad = math.radians(candidate["base_latitude"])
            candidate["latitude"] = candidate["base_latitude"] + math.degrees(
                drift_north / self.EARTH_RADIUS_M
            )
            candidate["longitude"] = candidate[
                "base_longitude"
            ] + math.degrees(
                drift_east
                / (
                    self.EARTH_RADIUS_M
                    * math.cos(base_lat_rad)
                )
            )

            candidate["base_relative_east_m"] = (
                candidate["base_east_m"] - aircraft_east
            )
            candidate["base_relative_north_m"] = (
                candidate["base_north_m"] - aircraft_north
            )
            candidate["base_distance_m"] = math.hypot(
                candidate["base_relative_east_m"],
                candidate["base_relative_north_m"],
            )

            candidate["relative_east_m"] = (
                candidate["base_relative_east_m"] + drift_east
            )
            candidate["relative_north_m"] = (
                candidate["base_relative_north_m"] + drift_north
            )
            candidate["distance_m"] = math.hypot(
                candidate["relative_east_m"],
                candidate["relative_north_m"],
            )

            candidate["drift_east_m"] = drift_east
            candidate["drift_north_m"] = drift_north
            candidate["drift_distance_m"] = distance
            candidate["thermal_height_agl_m"] = height

            # Widening and entrainment belong to the climb below cloud
            # base; inside the cloud the lift is set by in_cloud_lift_factor.
            profile_height_agl_m = candidate.get(
                "cloud_base_agl_m",
                candidate["max_height_agl_m"],
            )
            candidate["in_cloud_lift_factor"] = self._in_cloud_lift_factor(
                candidate,
                height,
            )

            core_radius_m, sink_ring_inner_radius_m, \
                    sink_ring_outer_radius_m = self._geometry_at_height(
                candidate,
                height,
                profile_height_agl_m,
            )
            candidate["core_radius_m"] = core_radius_m
            candidate["sink_ring_inner_radius_m"] = (
                sink_ring_inner_radius_m
            )
            candidate["sink_ring_outer_radius_m"] = (
                sink_ring_outer_radius_m
            )

            fade_fraction = candidate.get("edge_fade_fraction")
            candidate["bell_lift_factor"] = core_lift_factor(
                candidate["distance_m"],
                candidate["core_radius_m"],
                candidate["core_radius_m"] * fade_fraction
                if fade_fraction is not None
                else settings.force_core_edge_fade_start_m,
            )

            candidate["sink_ring_factor"] = self._sink_ring_factor(
                candidate["distance_m"],
                candidate["sink_ring_inner_radius_m"],
                candidate["sink_ring_outer_radius_m"],
            )
            candidate["shape_intensity"] = (
                candidate["lifecycle_factor"]
                * self._altitude_factor(
                    height,
                    candidate["max_height_agl_m"],
                )
                * self._entrainment_factor(
                    height,
                    profile_height_agl_m,
                )
                * candidate["in_cloud_lift_factor"]
                * candidate.get("environment_factor", 1.0)
                * candidate["bell_lift_factor"]
                * candidate.get("fade_factor", 1.0)
            )

    def _in_cloud_lift_factor(self, candidate, height):
        """Lift gained inside the cloud, growing with height above base.

        Condensation heats the rising air, so it keeps accelerating:
        with constant buoyancy the updraft grows as the square root of
        the height climbed. A shallow cloud ends before it gains much;
        the fade near the top models the decay of the updraft there.
        """
        base = candidate.get("cloud_base_agl_m")

        if base is None or height <= base:
            return 1.0

        scale_m = (
            CLOUD_THERMAL_STORM_IN_CLOUD_LIFT_SCALE_HEIGHT_M
            if candidate.get("storm")
            else CLOUD_THERMAL_IN_CLOUD_LIFT_SCALE_HEIGHT_M
        )

        boost = min(
            CLOUD_THERMAL_IN_CLOUD_LIFT_MAX_FACTOR,
            math.sqrt(1.0 + (height - base) / scale_m),
        )

        return 1.0 + (
            (boost - 1.0) * candidate.get("cloud_base_factor", 1.0)
        )

    def _geometry_at_height(
        self,
        candidate,
        height,
        max_height_agl_m,
    ):
        height_fraction = min(
            1.0,
            height / max(max_height_agl_m, 1.0),
        )
        expansion = 1.0 + (0.6 * height_fraction)

        return (
            candidate["base_core_radius_m"] * expansion,
            candidate["base_sink_ring_inner_radius_m"] * expansion,
            candidate["base_sink_ring_outer_radius_m"] * expansion,
        )

    def _entrainment_factor(
        self,
        height,
        max_height_agl_m,
    ):
        height_fraction = min(
            1.0,
            height / max(max_height_agl_m, 1.0),
        )
        return 1.0 - (0.30 * height_fraction)

    def _drift_offset(self, terrain_elevation_msl_m, altitude_msl_m, weather):
        height = max(0.0, altitude_msl_m - terrain_elevation_msl_m)

        if not weather.available:
            return 0.0, 0.0, 0.0, height

        distance = min(
            weather.wind_speed_mps
            * min(
                height / THERMAL_DRIFT_REFERENCE_CLIMB_MPS,
                THERMAL_DRIFT_MAX_TRANSPORT_SECONDS,
            ),
            THERMAL_DRIFT_MAX_DISTANCE_M,
        )
        bearing = math.radians(
            (weather.wind_direction_degrees + 180.0) % 360.0
        )
        return (
            distance * math.sin(bearing),
            distance * math.cos(bearing),
            distance,
            height,
        )

    def drift_saturation_height_m(self, weather):
        """Height above ground at which the thermal's wind drift stops growing.

        Below it the drift grows linearly with height. It stops at the
        transport-time limit, or earlier in strong wind at the distance limit.
        """
        transport_height_m = (
            THERMAL_DRIFT_MAX_TRANSPORT_SECONDS
            * THERMAL_DRIFT_REFERENCE_CLIMB_MPS
        )

        if (
            weather is None
            or not weather.available
            or weather.wind_speed_mps <= 0.0
        ):
            return transport_height_m

        return min(
            transport_height_m,
            THERMAL_DRIFT_MAX_DISTANCE_M
            * THERMAL_DRIFT_REFERENCE_CLIMB_MPS
            / weather.wind_speed_mps,
        )

    def soaring_profile(self, candidate, weather):
        """Where and how big a thermal is over its soarable height.

        The thermal leans downwind: at height h above ground its centre is
        displaced from the ground position by
        drift * min(1, h / drift_full_height_agl_m). The core radius grows
        linearly from core_radius_m at the ground to core_radius_top_m at
        top_agl_m. Neither depends on where the aircraft is.
        """
        profile_height_agl_m = candidate.get(
            "cloud_base_agl_m",
            candidate["max_height_agl_m"],
        )
        top_agl_m = max(
            1.0,
            min(candidate["max_height_agl_m"], profile_height_agl_m),
        )
        ground_msl_m = candidate["terrain_elevation_msl_m"]
        drift_east_m, drift_north_m, _, _ = self._drift_offset(
            ground_msl_m,
            ground_msl_m + top_agl_m,
            weather,
        )
        core_radius_top_m, _, _ = self._geometry_at_height(
            candidate,
            top_agl_m,
            profile_height_agl_m,
        )

        return {
            "ground_msl_m": ground_msl_m,
            "top_agl_m": top_agl_m,
            "core_radius_m": candidate["base_core_radius_m"],
            "core_radius_top_m": core_radius_top_m,
            "drift_east_m": drift_east_m,
            "drift_north_m": drift_north_m,
            "drift_full_height_agl_m": min(
                top_agl_m,
                self.drift_saturation_height_m(weather),
            ),
        }

    def _altitude_factor(self, height, max_height_agl_m):
        if height >= max_height_agl_m:
            return 0.0

        start = max_height_agl_m * THERMAL_TOP_FADE_START_FRACTION
        return (
            1.0
            if height <= start
            else 1.0
            - self._smoothstep(
                (height - start) / (max_height_agl_m - start)
            )
        )

    def _sink_ring_factor(self, distance, inner, outer):
        if distance <= inner or distance >= outer:
            return 0.0

        return math.sin(math.pi * (distance - inner) / (outer - inner))

    def _lifecycle_for_key(self, key):
        cycle = (
            THERMAL_LIFECYCLE_GROW_SECONDS
            + THERMAL_LIFECYCLE_MATURE_SECONDS
            + THERMAL_LIFECYCLE_DECAY_SECONDS
            + THERMAL_LIFECYCLE_DORMANT_SECONDS
        )
        offset = self._pulse_offsets.get(key)

        if offset is None:
            offset = (
                int.from_bytes(
                    hashlib.sha256(
                        f"updraft-thermal-life-v1:{key}".encode()
                    ).digest()[:8],
                    "big",
                )
                / 0xFFFFFFFFFFFFFFFF
                * cycle
            )

            if len(self._pulse_offsets) > 20000:
                self._pulse_offsets.clear()

            self._pulse_offsets[key] = offset

        return self._cycle_state(
            self.lifecycle_elapsed_seconds + offset,
            THERMAL_LIFECYCLE_GROW_SECONDS,
            THERMAL_LIFECYCLE_MATURE_SECONDS,
            THERMAL_LIFECYCLE_DECAY_SECONDS,
            THERMAL_LIFECYCLE_DORMANT_SECONDS,
        )

    def _cycle_state(self, time_seconds, grow, mature, decay, dormant):
        position = time_seconds % (grow + mature + decay + dormant)

        if position < grow:
            return "Growing", self._smoothstep(position / grow), position

        position -= grow

        if position < mature:
            return "Mature", 1.0, position

        position -= mature

        if position < decay:
            return (
                "Decaying",
                1.0 - self._smoothstep(position / decay),
                position,
            )

        return "Dormant", 0.0, position - decay

    def _smoothstep(self, value):
        value = max(0.0, min(1.0, value))
        return value * value * (3.0 - (2.0 * value))

    def _to_world_coordinates(self, east_m, north_m):
        latitude = math.radians(self._reference_latitude_degrees)
        return (
            self._reference_latitude_degrees
            + math.degrees(north_m / self.EARTH_RADIUS_M),
            self._reference_longitude_degrees
            + math.degrees(
                east_m / (self.EARTH_RADIUS_M * math.cos(latitude))
            ),
        )

    def _to_local_meters(self, latitude_degrees, longitude_degrees):
        reference = math.radians(self._reference_latitude_degrees)
        return (
            math.radians(
                longitude_degrees - self._reference_longitude_degrees
            )
            * self.EARTH_RADIUS_M
            * math.cos(reference),
            (math.radians(latitude_degrees) - reference)
            * self.EARTH_RADIUS_M,
        )
