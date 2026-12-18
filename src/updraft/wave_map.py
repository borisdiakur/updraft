"""World-fixed regional lee-wave terrain assessment and display/force geometry."""
import bisect
import math

from .constants import *


class WaveMap:
    EARTH_RADIUS_M = 6371000.0

    def __init__(self):
        self.message = "Waiting for terrain and weather data."
        self.status = "Unassessed"
        self.reference_latitude = None
        self.reference_longitude = None
        self.regional_cells = {}
        self.regional_keys = []
        self.regional_next = 0
        self.regional_scan_complete = False
        self.regional_scan_generation = 0
        self.regional_center_key = None
        self.regional_bounds = None
        self.regional_sources = []
        self.next_source_id = 1
        self.scan_visual_cells = []
        self.scan_visual_by_key = {}
        self.blocking_cells = []
        self.blocking_sorted = True
        self.aircraft_east_m = 0.0
        self.aircraft_north_m = 0.0
        self.wave_bands = []
        self.rotor_zones = []
        self.wind_to_bearing_degrees = None
        self.wind_speed_mps = 0.0
        self.wind_sample_label = "Unavailable"
        self.last_wind_to_bearing_degrees = None
        self.last_wind_speed_mps = 0.0
        self.last_wind_sample_label = "Unavailable"
        self.environment_eligible = False
        self.environment_message = "weather assessment pending"
        self.environment_close_reason = None
        self.environment_close_category = None
        self.environment_close_seconds = 0.0
        self.wave_reference = None
        self.wave_reference_source_id = None
        self.display_strength = 0.0
        self.altitude_factor = 1.0
        self.last_latitude = None
        self.last_longitude = None
        self.reposition_grace_seconds = 0.0
        self.terrain_available = False
        self.detection_dirty = True
        self.last_detection_bearing_degrees = None
        self.seconds_since_detection = 0.0
        self.blocked_source_count = 0
        self.band_spacing_m = WAVE_BAND_SPACING_MIN_M
        self._smoothed_band_spacing_m = None
        self._smoothed_geometry_wind_degrees = None
        self._smoothed_wind_speed_mps = None
        # Previous tick's emitted zones and the ghosts of vanished
        # ones, for the zone smoothing in `_smooth_zones`.
        self._previous_bands = []
        self._previous_rotors = []
        self._ghost_bands = []
        self._ghost_rotors = []
        self._geometry_built = False

    def update(
        self,
        latitude,
        longitude,
        altitude_msl_m,
        agl_m,
        terrain,
        weather,
        elapsed_seconds=0.25,
    ):
        if not self._valid(latitude, longitude):
            return

        if self.reference_latitude is None:
            self.reference_latitude = latitude
            self.reference_longitude = longitude

        elapsed_seconds = max(0.0, min(float(elapsed_seconds), 2.0))

        self._track_reposition(latitude, longitude, elapsed_seconds)

        self.aircraft_east_m, self.aircraft_north_m = self._relative(
            self.reference_latitude,
            self.reference_longitude,
            latitude,
            longitude,
        )

        self.altitude_factor = self._altitude_factor(
            altitude_msl_m,
            agl_m,
        )

        self._set_wind(weather)
        self._assess_environment(weather, elapsed_seconds)
        self._extend_regional_scan(latitude, longitude)

        self.terrain_available = bool(terrain.available)
        just_completed = self._probe_pending_cells(
            terrain,
            altitude_msl_m,
        )
        self.seconds_since_detection += elapsed_seconds

        if self._detection_due(just_completed):
            self.regional_scan_generation += 1
            # Source timers run on wall-clock time between detections, not
            # on the tick length, because detection runs far less often
            # than every tick. Capped so a long scan or a stall does not
            # promote a new source in one step.
            detection_elapsed = min(
                self.seconds_since_detection,
                WAVE_DETECTION_MAX_ELAPSED_SECONDS,
            )
            self.seconds_since_detection = 0.0
            self.detection_dirty = False
            self.last_detection_bearing_degrees = (
                self.wind_to_bearing_degrees
            )
            self._update_sources(
                self._candidates(self.regional_cells),
                detection_elapsed,
            )

        self._advance_source_lifecycle(elapsed_seconds)
        self._merge_overlapping_sources()
        self._expire_sources(
            latitude,
            longitude,
            elapsed_seconds,
        )
        self._assess_source_groups()
        self._assess_source_eligibility()
        self._update_render_strengths(elapsed_seconds)
        self._build_geometry(elapsed_seconds)
        self._update_wave_reference(weather)

        scanned = sum(
            self.regional_cells[key]["attempted"]
            for key in self.regional_keys
        )
        pending = len(self.regional_keys) - scanned

        self.status = self._status_text()

        state = (
            "complete"
            if self.regional_scan_complete
            else "stalled: terrain probe unavailable"
            if not self.terrain_available
            else "in progress"
        )
        self.message = (
            f"Regional scan {state}: "
            f"{scanned}/{len(self.regional_keys)} cells; "
            f"{pending} pending; generation "
            f"{self.regional_scan_generation}; sources "
            f"{len(self.regional_sources)}; "
            f"{self.blocked_source_count} blocked by downwind terrain. "
            f"{self.environment_message}. Altitude factor "
            f"{self.altitude_factor * 100:.0f}%. Diagnostic geometry; "
            "force applied only through the force backend when enabled."
        )

    def _status_text(self):
        if not self.regional_scan_complete:
            if not self.terrain_available:
                return "Scan stalled: terrain probe unavailable"

            return "Scanning terrain"

        if self.wave_bands:
            return "Eligible diagnostic"

        if self.wind_to_bearing_degrees is None:
            return "No wave geometry: no wind data"

        if not self.environment_eligible:
            return "No wave geometry: weather gate closed"

        if not self.regional_sources:
            return "No wave geometry: no ridge found"

        if self.blocked_source_count:
            return "No wave geometry: blocked by downwind terrain"

        return "No wave geometry: no eligible source"

    def _track_reposition(self, latitude, longitude, elapsed_seconds):
        if self.last_latitude is None:
            jumped = False
        else:
            jumped = (
                self._distance(
                    self.last_latitude,
                    self.last_longitude,
                    latitude,
                    longitude,
                )
                > WAVE_REPOSITION_JUMP_M
            )

        self.last_latitude = latitude
        self.last_longitude = longitude

        if jumped:
            self.reposition_grace_seconds = WAVE_REPOSITION_GRACE_SECONDS
        else:
            self.reposition_grace_seconds = max(
                0.0,
                self.reposition_grace_seconds - elapsed_seconds,
            )

    def _detection_due(self, just_completed):
        if (
            not self.regional_scan_complete
            or self.wind_to_bearing_degrees is None
        ):
            return False

        if (
            just_completed
            or self.detection_dirty
            or self.last_detection_bearing_degrees is None
        ):
            return True

        if self.seconds_since_detection < WAVE_DETECTION_MIN_INTERVAL_SECONDS:
            return False

        return (
            self._bearing_change(
                self.wind_to_bearing_degrees,
                self.last_detection_bearing_degrees,
            )
            > WAVE_DETECTION_WIND_CHANGE_DEGREES
        )

    def _bearing_change(self, first, second):
        return abs(((first - second + 180.0) % 360.0) - 180.0)

    def _altitude_factor(self, altitude_msl_m, agl_m):
        agl_m = max(0.0, float(agl_m))

        # Ground floor, then the smoothstep ramp above the minimum AGL.
        # (The previous form ramped up to ~1.0 below the minimum and then
        # restarted the smoothstep at 0 there, so the factor fell off a
        # cliff at 150 m.) Taking the max keeps the calibrated ramp above
        # ~266 m unchanged and the whole envelope monotonic.
        low_factor = max(
            WAVE_ALTITUDE_GROUND_FLOOR,
            self._smoothstep(
                (agl_m - WAVE_ALTITUDE_MINIMUM_AGL_M)
                / max(
                    1.0,
                    WAVE_ALTITUDE_FULL_STRENGTH_AGL_M
                    - WAVE_ALTITUDE_MINIMUM_AGL_M,
                )
            ),
        )

        altitude_msl_m = float(altitude_msl_m)

        if altitude_msl_m >= WAVE_ALTITUDE_TOP_M:
            high_factor = 0.0
        elif altitude_msl_m <= WAVE_ALTITUDE_TOP_FADE_START_MSL_M:
            high_factor = 1.0
        else:
            high_factor = 1.0 - self._smoothstep(
                (altitude_msl_m - WAVE_ALTITUDE_TOP_FADE_START_MSL_M)
                / (
                    WAVE_ALTITUDE_TOP_M
                    - WAVE_ALTITUDE_TOP_FADE_START_MSL_M
                )
            )

        return low_factor * high_factor

    def _smoothstep(self, value):
        value = max(0.0, min(1.0, value))
        return value * value * (3.0 - (2.0 * value))

    def _extend_regional_scan(self, latitude, longitude):
        half = WAVE_REGIONAL_HALF_SIZE_CELLS
        center_x, center_y = self._index(
            latitude,
            longitude,
            WAVE_REGIONAL_SPACING_M,
        )
        center_key = (center_x, center_y)

        if center_key == self.regional_center_key:
            return

        desired = []

        for y_index in range(
            center_y - half,
            center_y + half + 1,
        ):
            for x_index in range(
                center_x - half,
                center_x + half + 1,
            ):
                key = (x_index, y_index)
                desired.append(key)

                if key not in self.regional_cells:
                    cell_latitude, cell_longitude = self._location(
                        x_index,
                        y_index,
                        WAVE_REGIONAL_SPACING_M,
                    )
                    self.regional_cells[key] = {
                        "latitude": cell_latitude,
                        "longitude": cell_longitude,
                        "east_m": x_index * WAVE_REGIONAL_SPACING_M,
                        "north_m": y_index * WAVE_REGIONAL_SPACING_M,
                        "sample": None,
                        "attempted": False,
                        "attempts": 0,
                    }

        retain = half * 2

        self.regional_cells = {
            key: cell
            for key, cell in self.regional_cells.items()
            if (
                abs(key[0] - center_x) <= retain
                and abs(key[1] - center_y) <= retain
            )
        }

        self.regional_keys = sorted(
            (
                key
                for key in desired
                if key in self.regional_cells
            ),
            key=lambda key: (
                self.regional_cells[key]["attempted"],
                (key[0] - center_x) ** 2
                + (key[1] - center_y) ** 2,
                key,
            ),
        )

        self.regional_next = 0
        self.regional_scan_complete = all(
            self.regional_cells[key]["attempted"]
            for key in self.regional_keys
        )
        self.regional_center_key = center_key
        self.regional_bounds = (
            center_x - half,
            center_x + half,
            center_y - half,
            center_y + half,
        )
        self.detection_dirty = True
        self._rebuild_cell_views()

    def _probe_pending_cells(self, terrain, altitude_msl_m):
        if not terrain.available or self.regional_scan_complete:
            return False

        probes = 0

        while probes < WAVE_REGIONAL_PROBES_PER_TICK:
            # Skip cells that are settled (sampled, or out of retries).
            while self.regional_next < len(self.regional_keys) and (
                self.regional_cells[self.regional_keys[self.regional_next]][
                    "attempted"
                ]
            ):
                self.regional_next += 1

            if self.regional_next >= len(self.regional_keys):
                if all(
                    self.regional_cells[key]["attempted"]
                    for key in self.regional_keys
                ):
                    break

                # A missed probe stays pending for a later pass instead
                # of being written off as "no terrain" forever.
                self.regional_next = 0
                continue

            key = self.regional_keys[self.regional_next]
            self.regional_next += 1
            cell = self.regional_cells[key]

            cell["attempts"] = cell.get("attempts", 0) + 1
            cell["sample"] = terrain.sample_location(
                cell["latitude"],
                cell["longitude"],
                altitude_msl_m,
            )
            # Settled once terrain answers, or once the retry budget is
            # spent (a cell the probe can never hit must not stall the
            # scan forever).
            cell["attempted"] = (
                cell["sample"] is not None
                or cell["attempts"] >= WAVE_REGIONAL_PROBE_MAX_ATTEMPTS
            )
            probes += 1
            self._record_probed_cell(key, cell)

        if all(
            self.regional_cells[key]["attempted"]
            for key in self.regional_keys
        ):
            self.regional_scan_complete = True
            return True

        return False

    # Terrain assessment -------------------------------------------------

    @staticmethod
    def _fill_elevation_gaps(elevations):
        """Interior missing cells interpolated from their row, then column.

        Cells outside the sampled span are left missing: extending the
        terrain flat past the scan edge is the caller's business, and a
        filled value there could invent a drop no probe measured. Row
        fills feed the column pass, so a hole surrounded on both axes is
        still bridged.
        """
        filled = dict(elevations)

        # Along each axis in turn: group cells by the other coordinate,
        # then interpolate between consecutive known cells on the line.
        for along_axis in (0, 1):
            across_axis = 1 - along_axis
            lines = {}

            for key in list(filled):
                lines.setdefault(key[across_axis], []).append(key)

            for keys in lines.values():
                keys.sort(key=lambda key: key[along_axis])

                for first, second in zip(keys, keys[1:]):
                    span = second[along_axis] - first[along_axis]

                    if span <= 1:
                        continue

                    first_value = filled[first]
                    second_value = filled[second]

                    for step in range(1, span):
                        key = list(first)
                        key[along_axis] = first[along_axis] + step
                        key = tuple(key)

                        if key not in filled:
                            filled[key] = first_value + (
                                second_value - first_value
                            ) * step / span

        return filled

    @staticmethod
    def _smoothed_elevations(elevations):
        """One light cross-shaped smoothing pass (centre weight 2).

        Single 500 m cells are noisy drop measurements; this keeps a
        linear slope unchanged while softening one-cell spikes. Weights
        renormalise over whichever neighbours are present.
        """
        smoothed = {}

        for (x_index, y_index), elevation in elevations.items():
            total = 2.0 * elevation
            weight = 2.0

            for neighbor_key in (
                (x_index + 1, y_index),
                (x_index - 1, y_index),
                (x_index, y_index + 1),
                (x_index, y_index - 1),
            ):
                neighbor = elevations.get(neighbor_key)

                if neighbor is not None:
                    total += neighbor
                    weight += 1.0

            smoothed[(x_index, y_index)] = total / weight

        return smoothed

    def _candidates(self, cells):
        if self.wind_to_bearing_degrees is None or self.regional_bounds is None:
            return []

        sampled = {
            key: cell["sample"]["elevation_msl_m"]
            for key, cell in cells.items()
            if self._dry(cell)
        }

        if len(sampled) < WAVE_MIN_CREST_POINTS:
            return []

        # Interior holes (a missed probe, a wet cell inside the scan) are
        # bridged by interpolation, then everything gets one light
        # smoothing pass so a single noisy cell cannot set the drop.
        # Crests are still only reported on genuinely sampled cells.
        elevations = self._smoothed_elevations(
            self._fill_elevation_gaps(sampled)
        )

        wind_x, wind_y = self._vector(self.wind_to_bearing_degrees, 1.0)
        cross_x, cross_y = wind_y, -wind_x

        elevation_at = elevations.get
        downwind_offsets = [
            (wind_x * step, wind_y * step)
            for step in range(1, WAVE_LEE_PROFILE_CELLS + 1)
        ]
        upwind_offsets = [
            (-wind_x * step, -wind_y * step)
            for step in range(1, WAVE_LEE_PROFILE_CELLS + 1)
        ]
        lines = {}

        for x_index, y_index in sampled:
            elevation = elevations[(x_index, y_index)]

            # A crest has no higher ground just upwind. Without this the
            # whole lee flank of a mountain counts as a crest.
            if any(
                (
                    upwind := elevation_at(
                        (
                            round(x_index + offset_x),
                            round(y_index + offset_y),
                        )
                    )
                )
                is not None
                and upwind > elevation + WAVE_CREST_UPWIND_TOLERANCE_M
                for offset_x, offset_y in upwind_offsets
            ):
                continue

            lee_drop = 0.0

            for offset_x, offset_y in downwind_offsets:
                downwind = elevation_at(
                    (
                        round(x_index + offset_x),
                        round(y_index + offset_y),
                    )
                )

                if downwind is None:
                    # The lee profile ends at unscanned terrain. Interior
                    # holes were filled above, so a missing cell here is
                    # past the sampled ground: do not skip over it to a
                    # distant low cell and call the difference a drop.
                    break

                drop = elevation - downwind

                if drop > lee_drop:
                    lee_drop = drop

            if lee_drop < WAVE_MIN_CREST_DROP_M:
                continue

            line_key = round(x_index * cross_x + y_index * cross_y)
            lines.setdefault(line_key, []).append(
                (
                    lee_drop,
                    x_index * wind_x + y_index * wind_y,
                    x_index,
                    y_index,
                    elevation,
                )
            )

        return self._crest_runs(
            {
                line_key: self._line_barriers(entries)
                for line_key, entries in lines.items()
            }
        )

    def _line_barriers(self, entries):
        entries.sort(key=lambda entry: entry[0], reverse=True)
        separation = (
            WAVE_CREST_CANDIDATE_SEPARATION_M / WAVE_REGIONAL_SPACING_M
        )
        picked = []

        for entry in entries:
            if all(
                abs(entry[1] - chosen[1]) >= separation
                for chosen in picked
            ):
                picked.append(entry)

                if len(picked) >= WAVE_CREST_CANDIDATES_PER_LINE:
                    break

        return picked

    def _crest_runs(self, lines):
        maximum_gap = (
            WAVE_CREST_LINE_MAX_ALONG_WIND_GAP_M
            / WAVE_REGIONAL_SPACING_M
        )
        penalty = (
            WAVE_CREST_CHAIN_DRIFT_PENALTY_M
            * WAVE_REGIONAL_SPACING_M
            / 1000.0
        )
        seeds = sorted(
            (
                (entry, line_key)
                for line_key, entries in lines.items()
                for entry in entries
            ),
            key=lambda seed: seed[0][0],
            reverse=True,
        )
        used = set()
        candidates = []

        for entry, line_key in seeds:
            if (line_key, entry[2], entry[3]) in used:
                continue

            chain = {line_key: entry}
            used.add((line_key, entry[2], entry[3]))

            for step in (1, -1):
                current = entry
                next_line = line_key + step
                misses = 0

                # A saddle or notch in the crest leaves a few rows
                # without a crest cell. Carry on across up to
                # WAVE_CREST_MAX_GAP_ROWS of them.
                while misses <= WAVE_CREST_MAX_GAP_ROWS:
                    following = (
                        self._next_on_crest(
                            lines[next_line],
                            current,
                            next_line,
                            used,
                            maximum_gap,
                            penalty,
                        )
                        if next_line in lines
                        else None
                    )

                    if following is None:
                        misses += 1
                        next_line += step
                        continue

                    chain[next_line] = following
                    used.add((next_line, following[2], following[3]))
                    current = following
                    next_line += step
                    misses = 0

            accepted = self._add_candidate(
                candidates,
                [chain[key] for key in sorted(chain)],
            )

            if accepted:
                self._claim_shadow(lines, chain, used)

        return candidates

    def _claim_shadow(self, lines, chain, used):
        shadow = WAVE_CREST_SHADOW_M / WAVE_REGIONAL_SPACING_M

        for line_key, chosen in chain.items():
            for entry in lines[line_key]:
                if abs(entry[1] - chosen[1]) <= shadow:
                    used.add((line_key, entry[2], entry[3]))

    def _next_on_crest(
        self,
        entries,
        current,
        line_key,
        used,
        maximum_gap,
        penalty,
    ):
        best = None
        best_score = None

        for entry in entries:
            if (line_key, entry[2], entry[3]) in used:
                continue

            drift = abs(entry[1] - current[1])

            if drift > maximum_gap:
                continue

            score = entry[0] - penalty * drift

            if best_score is None or score > best_score:
                best = entry
                best_score = score

        return best

    def _add_candidate(self, candidates, run):
        if len(run) < WAVE_MIN_CREST_POINTS:
            return False

        points = [
            (
                entry[2] * WAVE_REGIONAL_SPACING_M,
                entry[3] * WAVE_REGIONAL_SPACING_M,
            )
            for entry in run
        ]
        full_center_east_m = sum(point[0] for point in points) / len(points)
        full_center_north_m = sum(point[1] for point in points) / len(points)

        axis_east, axis_north = self._principal_axis(
            points,
            full_center_east_m,
            full_center_north_m,
        )
        projections = [
            (point[0] - full_center_east_m) * axis_east
            + (point[1] - full_center_north_m) * axis_north
            for point in points
        ]

        if max(projections) - min(projections) < (
            WAVE_MIN_CONTIGUOUS_RIDGE_SPAN_M
        ):
            return False

        # The source is only as long as the crest itself. The chain also
        # runs down the flanks, which would make an isolated peak look
        # like a ridge as wide as its whole foot.
        crest = self._crest_segment(run)
        crest_points = [
            (
                entry[2] * WAVE_REGIONAL_SPACING_M,
                entry[3] * WAVE_REGIONAL_SPACING_M,
            )
            for entry in crest
        ]
        center_east_m = sum(point[0] for point in crest_points) / len(
            crest_points
        )
        center_north_m = sum(point[1] for point in crest_points) / len(
            crest_points
        )
        crest_projections = [
            (point[0] - center_east_m) * axis_east
            + (point[1] - center_north_m) * axis_north
            for point in crest_points
        ]
        span_m = max(crest_projections) - min(crest_projections)

        bearing_degrees = self._bearing(axis_east, axis_north)
        mean_drop_m = sum(entry[0] for entry in crest) / len(crest)
        crest_elevation_msl_m = max(entry[4] for entry in crest)
        crosswind_angle_degrees = self._axis_difference(
            self.wind_to_bearing_degrees,
            bearing_degrees,
        )
        latitude, longitude = self._offset(
            self.reference_latitude,
            self.reference_longitude,
            center_east_m,
            center_north_m,
        )

        candidates.append(
            {
                "latitude": latitude,
                "longitude": longitude,
                "east_m": center_east_m,
                "north_m": center_north_m,
                "bearing_degrees": bearing_degrees,
                "span_m": span_m,
                "mean_drop_m": mean_drop_m,
                "crest_elevation_msl_m": crest_elevation_msl_m,
                "half_length_m": self._band_half_length(
                    span_m,
                    crest,
                    axis_east,
                    axis_north,
                ),
                "crest_shape": self._crest_shape(
                    crest,
                    crest_points,
                    center_east_m,
                    center_north_m,
                    axis_east,
                    axis_north,
                ),
                "score": (
                    span_m
                    * mean_drop_m
                    * math.sin(math.radians(crosswind_angle_degrees))
                ),
                "terrain_strength": self._terrain_strength(
                    mean_drop_m,
                    span_m,
                ),
            }
        )

        return True

    def _crest_segment(self, run):
        """Contiguous part of the chain near the top of the crest.

        "Near" is half the ridge's own relief, so a high ridge keeps its
        length over small dips while a lone cone is cut to its summit.
        """
        peak = max(range(len(run)), key=lambda index: run[index][4])
        mean_drop_m = sum(entry[0] for entry in run) / len(run)
        floor = run[peak][4] - max(
            WAVE_CREST_ELEVATION_BAND_M,
            WAVE_CREST_BAND_RELIEF_FRACTION * mean_drop_m,
        )
        first = last = peak

        while first > 0 and run[first - 1][4] >= floor:
            first -= 1

        while last < len(run) - 1 and run[last + 1][4] >= floor:
            last += 1

        return run[first : last + 1]

    def _principal_axis(self, points, center_east_m, center_north_m):
        east_east = 0.0
        north_north = 0.0
        east_north = 0.0

        for east, north in points:
            east -= center_east_m
            north -= center_north_m
            east_east += east * east
            north_north += north * north
            east_north += east * north

        angle = 0.5 * math.atan2(
            2.0 * east_north,
            east_east - north_north,
        )

        return math.cos(angle), math.sin(angle)

    def _crest_shape(
        self,
        crest,
        crest_points,
        center_east_m,
        center_north_m,
        axis_east,
        axis_north,
    ):
        """Bend of the crest segment, as stations in the crest axis frame.

        Each station is ``(along_m, cross_m, width_factor)`` relative to
        the crest centre: ``along`` along the principal axis, ``cross``
        sideways from the straight axis (the bend), and the width factor
        scaled by that station's lee drop relative to the crest mean, so
        a weak stretch of ridge makes a narrower band. Coordinates come
        off a 500 m cell grid, so cross and drop get one three-point
        smoothing pass before the stations are thinned to
        ``WAVE_SHAPE_MAX_STATIONS`` (ends kept).
        """
        if len(crest) < 2 or len(crest) != len(crest_points):
            return None

        # Cross unit for bearing + 90 degrees, matching the frame the
        # force and the UI decompose zones in.
        cross_east, cross_north = axis_north, -axis_east
        raw = []

        for entry, (east_m, north_m) in zip(crest, crest_points):
            rel_east = east_m - center_east_m
            rel_north = north_m - center_north_m
            raw.append(
                (
                    rel_east * axis_east + rel_north * axis_north,
                    rel_east * cross_east + rel_north * cross_north,
                    float(entry[0]),
                )
            )

        raw.sort(key=lambda station: station[0])
        mean_drop_m = sum(station[2] for station in raw) / len(raw)
        smoothed = []

        for index, (along_m, cross_m, drop_m) in enumerate(raw):
            window = raw[max(0, index - 1) : index + 2]
            smoothed.append(
                (
                    along_m,
                    sum(station[1] for station in window) / len(window),
                    sum(station[2] for station in window) / len(window),
                )
            )

        stations = []
        for along_m, cross_m, drop_m in smoothed:
            if mean_drop_m > 0.0:
                ratio = max(0.0, min(1.0, drop_m / mean_drop_m))
            else:
                ratio = 1.0
            stations.append(
                (
                    along_m,
                    cross_m,
                    WAVE_SHAPE_STRENGTH_WIDTH_MIN
                    + (1.0 - WAVE_SHAPE_STRENGTH_WIDTH_MIN) * ratio,
                )
            )

        if len(stations) > WAVE_SHAPE_MAX_STATIONS:
            picked = []

            for pick in range(WAVE_SHAPE_MAX_STATIONS):
                index = round(
                    pick
                    * (len(stations) - 1)
                    / (WAVE_SHAPE_MAX_STATIONS - 1)
                )
                if not picked or index != picked[-1]:
                    picked.append(index)

            stations = [stations[index] for index in picked]

        return tuple(stations)

    def _band_shape(self, crest_shape, half_length_m):
        """Crest shape made zone-relative: clipped/extended to the zone
        ends and tapered there.

        Stations are relative to the crest centre, and a band centre is
        the crest centre translated downwind by the same vector that
        translates every crest point, so the stations carry over to a
        band (and rotor) unchanged apart from the ends: stations past
        ``half_length_m`` clip to it, missing ends extend flat to it
        (a crest shorter than the minimum band, or one cut off by the
        scan edge), and the last ``WAVE_SHAPE_END_TAPER_START_FRACTION``
        of each side tapers to ``WAVE_SHAPE_END_WIDTH_FRACTION``.
        Returns ``None`` when there is no usable crest shape, leaving
        the rectangle behaviour in the force and the drawing.
        """
        if (
            not crest_shape
            or len(crest_shape) < 2
            or half_length_m <= 0.0
        ):
            return None

        stations = []
        for along_m, cross_m, width_factor in crest_shape:
            along_m = max(-half_length_m, min(half_length_m, along_m))

            if stations and along_m <= stations[-1][0]:
                continue

            stations.append((along_m, cross_m, width_factor))

        if len(stations) < 2:
            return None

        if stations[0][0] > -half_length_m:
            stations.insert(
                0, (-half_length_m, stations[0][1], stations[0][2])
            )

        if stations[-1][0] < half_length_m:
            stations.append(
                (half_length_m, stations[-1][1], stations[-1][2])
            )

        shaped = []
        taper_span = 1.0 - WAVE_SHAPE_END_TAPER_START_FRACTION

        for along_m, cross_m, width_factor in stations:
            fraction = abs(along_m) / half_length_m

            if fraction > WAVE_SHAPE_END_TAPER_START_FRACTION:
                taper = self._smoothstep(
                    (fraction - WAVE_SHAPE_END_TAPER_START_FRACTION)
                    / taper_span
                )
                width_factor *= 1.0 - (
                    1.0 - WAVE_SHAPE_END_WIDTH_FRACTION
                ) * taper

            shaped.append((along_m, cross_m, width_factor))

        return tuple(shaped)

    def _band_half_length(self, span_m, run, axis_east, axis_north):
        first, last = run[0], run[-1]
        first_along = first[2] * axis_east + first[3] * axis_north
        last_along = last[2] * axis_east + last[3] * axis_north
        sign = -1.0 if first_along <= last_along else 1.0
        ends = (
            (first, sign),
            (last, -sign),
        )

        # The crest is cut off only if it would carry on, along its own
        # axis, into terrain that has not been scanned. A peak that merely
        # sits near the edge of the scan is not cut off.
        truncated = False

        for entry, direction in (
            ends if first is not last else ((first, 1.0), (first, -1.0))
        ):
            beyond = self.regional_cells.get(
                (
                    round(entry[2] + 1.5 * direction * axis_east),
                    round(entry[3] + 1.5 * direction * axis_north),
                )
            )

            if beyond is None or not beyond["attempted"]:
                truncated = True

        if truncated:
            return WAVE_BAND_MAX_HALF_LENGTH_M

        return max(
            WAVE_BAND_HALF_LENGTH_M,
            min(WAVE_BAND_MAX_HALF_LENGTH_M, span_m / 2.0),
        )

    def _terrain_strength(self, mean_drop_m, span_m):
        relief_factor = min(
            1.0,
            mean_drop_m / WAVE_STRONG_RELIEF_M,
        )
        # A crest wider than about one wavelength (twice the band
        # spacing) behaves like a long ridge; a narrower one, such as a
        # lone peak, still makes a wave, only somewhat weaker.
        span_factor = WAVE_SPAN_STRENGTH_FLOOR + (
            1.0 - WAVE_SPAN_STRENGTH_FLOOR
        ) * min(1.0, span_m / (2.0 * self._band_spacing()))

        return max(
            0.05,
            min(1.0, relief_factor * span_factor),
        )

    def _wind_strength_factor(
        self, across_mps, minimum_mps=WAVE_MIN_CROSSWIND_MPS
    ):
        """Share of full strength from the across-ridge wind component.

        Zero at the minimum crosswind and one at the strong value, with
        no floor: a just-eligible wind makes a just-visible wave instead
        of jumping straight to half strength at the gate. ``minimum_mps``
        is the hysteresis-aware floor (the drop threshold while a source
        is already eligible; see `_set_source_eligibility`).
        """
        fraction = (across_mps - minimum_mps) / max(
            1.0,
            WAVE_STRONG_CROSSWIND_MPS - minimum_mps,
        )

        return max(0.0, min(1.0, fraction))

    # Source lifecycle ---------------------------------------------------

    def _update_sources(self, candidates, elapsed_seconds):
        candidates.sort(
            key=lambda candidate: candidate["score"],
            reverse=True,
        )

        active = [
            source
            for source in self.regional_sources
            if not source.get("removing", False)
        ]
        fading = [
            source
            for source in self.regional_sources
            if source.get("removing", False)
        ]
        matched = set()

        for source in active:
            candidate = self._nearest_matching_candidate(
                source,
                candidates,
                matched,
            )

            if candidate is not None:
                self._confirm_source(source, candidate, elapsed_seconds)
                matched.add(id(candidate))
            elif (
                source.get("state") != "active"
                or self._source_observable(source)
            ):
                self._miss_source(source, elapsed_seconds)
            # else: an established source whose crest is outside the
            # scanned window cannot be detected right now (e.g. far
            # upwind while the glider rides its far bands). That is
            # not a miss — coast at the last confirmed state instead
            # of fading a wave the pilot may be flying into. Pose,
            # strength and eligibility keep updating from wind alone;
            # retention distance still expires it eventually.

        for candidate in candidates:
            if id(candidate) in matched:
                continue

            if any(
                self._source_footprints_overlap(candidate, source)
                for source in active
                if source.get("state") != "fading"
            ):
                continue

            if len(active) >= WAVE_MAX_SOURCES:
                continue

            revived = self._revivable_source(candidate, fading)

            if revived is not None:
                fading.remove(revived)
                self._revive_source(revived, candidate)
                active.append(revived)
            else:
                active.append(self._new_source(candidate))

            matched.add(id(candidate))

        self.regional_sources = active + fading

    def _source_observable(self, source):
        """Whether the current scan window covers this source's crest.

        Detection candidates only come from the scanned window, so a
        source outside it misses by construction, not by evidence.
        The crest's centre and both segment ends count (a long ridge
        can reach into the window while its centre is outside it),
        with a small margin. Without bounds (unit tests, startup)
        everything counts as observable, the previous behaviour.
        """
        if self.regional_bounds is None:
            return True

        min_x, max_x, min_y, max_y = self.regional_bounds
        margin_m = WAVE_SOURCE_OBSERVABLE_MARGIN_M
        east_low = min_x * WAVE_REGIONAL_SPACING_M - margin_m
        east_high = max_x * WAVE_REGIONAL_SPACING_M + margin_m
        north_low = min_y * WAVE_REGIONAL_SPACING_M - margin_m
        north_high = max_y * WAVE_REGIONAL_SPACING_M + margin_m
        along_east, along_north = self._vector(
            source["bearing_degrees"],
            1.0,
        )
        half_length_m = source.get("half_length_m", 0.0)

        for scale in (-1.0, 0.0, 1.0):
            east_m = source["east_m"] + scale * half_length_m * along_east
            north_m = (
                source["north_m"] + scale * half_length_m * along_north
            )

            if east_low <= east_m <= east_high and (
                north_low <= north_m <= north_high
            ):
                return True

        return False

    def _revivable_source(self, candidate, fading):
        """Nearest fading source whose footprint the candidate overlaps.

        Reusing it avoids a second source (and a second set of lenticular
        clouds) stacked on the one that is still fading out.
        """
        nearest = None
        nearest_distance = float("inf")

        for source in fading:
            if "faded_from" not in source:
                continue

            if not self._source_footprints_overlap(candidate, source):
                continue

            distance = math.hypot(
                candidate["east_m"] - source["east_m"],
                candidate["north_m"] - source["north_m"],
            )

            if distance < nearest_distance:
                nearest = source
                nearest_distance = distance

        return nearest

    def _revive_source(self, source, candidate):
        source["state"] = source.pop("faded_from")
        source["removing"] = False
        source["crossfade_remaining_seconds"] = 0.0
        source["missing_seconds"] = 0.0
        source["relocation_seconds"] = 0.0
        source["ineligible_seconds"] = 0.0
        source["blocked_seconds"] = 0.0
        source["blocked_downwind_m"] = float("inf")
        source["terrain_strength"] = candidate["terrain_strength"]
        source["span_m"] = candidate["span_m"]
        source["mean_drop_m"] = candidate["mean_drop_m"]
        source["score"] = candidate["score"]
        source["half_length_m"] = candidate["half_length_m"]
        if candidate.get("crest_shape") is not None:
            source["crest_shape"] = candidate["crest_shape"]
        source["crest_elevation_msl_m"] = candidate[
            "crest_elevation_msl_m"
        ]
        source["target_east_m"] = candidate["east_m"]
        source["target_north_m"] = candidate["north_m"]
        source["target_latitude"] = candidate["latitude"]
        source["target_longitude"] = candidate["longitude"]
        source["target_bearing_degrees"] = candidate["bearing_degrees"]

    def _begin_fade(self, source, revivable=True):
        if revivable:
            source["faded_from"] = source["state"]
        else:
            source.pop("faded_from", None)

        source["state"] = "fading"
        source["removing"] = True
        source["crossfade_remaining_seconds"] = (
            WAVE_SOURCE_REPLACEMENT_CROSSFADE_SECONDS
        )

    def _merge_overlapping_sources(self):
        """Fade the weaker of any two live sources on the same ridge."""
        live = sorted(
            (
                source
                for source in self.regional_sources
                if not source.get("removing", False)
            ),
            key=lambda source: (
                source["state"] == "active",
                source["confidence"],
                source["score"],
            ),
            reverse=True,
        )
        kept = []

        for source in live:
            if any(
                self._source_footprints_overlap(source, keeper)
                for keeper in kept
            ):
                # Revivable: if the keeper later dies, this source can
                # resume from its faded state instead of the ridge
                # having to re-promote from candidate.
                self._begin_fade(source)
            else:
                kept.append(source)

    def _confirm_source(self, source, candidate, elapsed_seconds):
        source["missing_seconds"] = 0.0
        source["candidate_age_seconds"] += elapsed_seconds
        source["confidence"] = min(
            1.0,
            source["confidence"]
            + WAVE_SOURCE_CONFIDENCE_RISE_PER_SECOND * elapsed_seconds,
        )

        distance = math.hypot(
            candidate["east_m"] - source["east_m"],
            candidate["north_m"] - source["north_m"],
        )
        bearing_change = self._axis_difference(
            source["bearing_degrees"],
            candidate["bearing_degrees"],
        )

        if (
            distance >= WAVE_SOURCE_RELOCATION_DISTANCE_M
            or bearing_change >= WAVE_SOURCE_MAX_TARGET_TURN_DEGREES
        ):
            source["relocation_seconds"] += elapsed_seconds
        else:
            source["relocation_seconds"] = 0.0

        relocated = (
            source["relocation_seconds"]
            >= WAVE_SOURCE_RELOCATION_CONFIRM_SECONDS
        )
        # Determinism for established waves: terrain does not change,
        # so once a source is active and rendering at a substantial
        # share, per-detection candidate variations (span/chaining
        # shifting as the scan window slides) must not morph its
        # geometry or strength every ~20 s. Geometry refreshes only
        # for candidates, weak actives, or a relocation-confirmed
        # re-identification. Pose targets below already gate on the
        # same relocation confirm; confidence/missing still update.
        established = (
            source["state"] == "active"
            and source.get("render_strength", 0.0) >= 0.3
        )

        if source["state"] == "candidate" or relocated or not established:
            source["terrain_strength"] = candidate["terrain_strength"]
            source["span_m"] = candidate["span_m"]
            source["mean_drop_m"] = candidate["mean_drop_m"]
            source["score"] = candidate["score"]
            source["half_length_m"] = candidate["half_length_m"]
            if candidate.get("crest_shape") is not None:
                source["crest_shape"] = candidate["crest_shape"]
            source["crest_elevation_msl_m"] = candidate[
                "crest_elevation_msl_m"
            ]

        if source["state"] == "candidate" or relocated:
            source["target_east_m"] = candidate["east_m"]
            source["target_north_m"] = candidate["north_m"]
            source["target_latitude"] = candidate["latitude"]
            source["target_longitude"] = candidate["longitude"]
            source["target_bearing_degrees"] = candidate[
                "bearing_degrees"
            ]

        if (
            source["state"] == "candidate"
            and source["confidence"] >= WAVE_SOURCE_PROMOTION_CONFIDENCE
            and source["candidate_age_seconds"]
            >= WAVE_SOURCE_PROMOTION_SECONDS
        ):
            source["state"] = "active"

    def _miss_source(self, source, elapsed_seconds):
        source["missing_seconds"] += elapsed_seconds
        source["confidence"] = max(
            0.0,
            source["confidence"]
            - WAVE_SOURCE_CONFIDENCE_FALL_PER_SECOND * elapsed_seconds,
        )

        if (
            source["state"] == "candidate"
            and source["confidence"] <= 0.0
        ) or (
            source["state"] == "active"
            and source["missing_seconds"]
            >= WAVE_SOURCE_MISSING_GRACE_SECONDS
        ):
            self._begin_fade(source)

    def _advance_source_lifecycle(self, elapsed_seconds):
        for source in self.regional_sources:
            self._smooth_source_pose(source, elapsed_seconds)

    def _smooth_source_pose(self, source, elapsed_seconds):
        if source.get("state") not in ("candidate", "active"):
            return

        position_alpha = self._transition_alpha(
            elapsed_seconds,
            WAVE_SOURCE_POSITION_TRANSITION_SECONDS,
        )
        bearing_alpha = self._transition_alpha(
            elapsed_seconds,
            WAVE_SOURCE_BEARING_TRANSITION_SECONDS,
        )

        delta_east = source["target_east_m"] - source["east_m"]
        delta_north = source["target_north_m"] - source["north_m"]
        distance = math.hypot(delta_east, delta_north)

        if distance > WAVE_SOURCE_MAX_TARGET_SHIFT_M:
            scale = WAVE_SOURCE_MAX_TARGET_SHIFT_M / distance
            delta_east *= scale
            delta_north *= scale

        source["east_m"] += delta_east * position_alpha
        source["north_m"] += delta_north * position_alpha

        turn = (
            (
                source["target_bearing_degrees"]
                - source["bearing_degrees"]
                + 180.0
            )
            % 360.0
        ) - 180.0
        turn = max(
            -WAVE_SOURCE_MAX_TARGET_TURN_DEGREES,
            min(WAVE_SOURCE_MAX_TARGET_TURN_DEGREES, turn),
        )
        source["bearing_degrees"] = (
            source["bearing_degrees"] + turn * bearing_alpha
        ) % 360.0

        source["latitude"], source["longitude"] = self._offset(
            self.reference_latitude,
            self.reference_longitude,
            source["east_m"],
            source["north_m"],
        )
        source["display_latitude"] = source["latitude"]
        source["display_longitude"] = source["longitude"]
        source["display_bearing_degrees"] = source["bearing_degrees"]

    def _transition_alpha(self, elapsed_seconds, transition_seconds):
        return 1.0 - math.exp(
            -elapsed_seconds / max(0.001, transition_seconds)
        )

    def _nearest_matching_candidate(
        self,
        source,
        candidates,
        matched,
    ):
        """Find the candidate that is the same crest as this source.

        Matched across the crest rather than by plain distance: the
        detected centroid slides along a long ridge as the scanned
        region moves with the glider, so centroid distance alone made a
        ridge look like a different ridge and dropped the source.

        Bearing agreement is preferred but not required: the bearing
        estimate jumps when a wind veer re-partitions the crest lines
        or the scan window clips a different segment of the same
        ridge, and a cross/along match on the same crest line is
        stronger evidence of identity than the bearing estimate.
        Falling back to it keeps an established source matched (and
        its pose smoothing then walks the bearing over) instead of
        letting it miss detections it should have matched.
        """
        nearest = None
        nearest_cross_m = float("inf")
        fallback = None
        fallback_cross_m = float("inf")

        for candidate in candidates:
            if id(candidate) in matched:
                continue

            east, north = self._relative(
                source["latitude"],
                source["longitude"],
                candidate["latitude"],
                candidate["longitude"],
            )
            along_east, along_north = self._vector(
                source["bearing_degrees"],
                1.0,
            )
            cross_east, cross_north = self._vector(
                source["bearing_degrees"] + 90.0,
                1.0,
            )
            along_m = abs((east * along_east) + (north * along_north))
            cross_m = abs((east * cross_east) + (north * cross_north))

            if not (
                cross_m < WAVE_SOURCE_CROSS_CREST_MATCH_M
                and along_m < WAVE_SOURCE_ALONG_CREST_MATCH_M
            ):
                continue

            if cross_m < fallback_cross_m:
                fallback = candidate
                fallback_cross_m = cross_m

            if (
                self._axis_difference(
                    source["bearing_degrees"],
                    candidate["bearing_degrees"],
                )
                <= WAVE_SOURCE_FOOTPRINT_AXIS_DIFFERENCE_DEGREES
                and cross_m < nearest_cross_m
            ):
                nearest = candidate
                nearest_cross_m = cross_m

        return nearest if nearest is not None else fallback

    def _source_footprints_overlap(self, candidate, source):
        bearing = source["bearing_degrees"]
        east = candidate["east_m"] - source["east_m"]
        north = candidate["north_m"] - source["north_m"]

        along_east, along_north = self._vector(
            bearing,
            1.0,
        )
        cross_east, cross_north = self._vector(
            bearing + 90.0,
            1.0,
        )

        return (
            abs(east * along_east + north * along_north)
            < WAVE_SOURCE_FOOTPRINT_ALONG_RIDGE_M
            and abs(east * cross_east + north * cross_north)
            < WAVE_SOURCE_FOOTPRINT_CROSS_RIDGE_M
        )

    def _new_source(self, candidate):
        source_id = self.next_source_id
        self.next_source_id += 1

        return {
            "source_id": source_id,
            "latitude": candidate["latitude"],
            "longitude": candidate["longitude"],
            "east_m": candidate["east_m"],
            "north_m": candidate["north_m"],
            "bearing_degrees": candidate["bearing_degrees"],
            "target_latitude": candidate["latitude"],
            "target_longitude": candidate["longitude"],
            "target_east_m": candidate["east_m"],
            "target_north_m": candidate["north_m"],
            "target_bearing_degrees": candidate["bearing_degrees"],
            "terrain_strength": candidate["terrain_strength"],
            "span_m": candidate["span_m"],
            "mean_drop_m": candidate["mean_drop_m"],
            "half_length_m": candidate["half_length_m"],
            "crest_shape": candidate.get("crest_shape"),
            "strength": 0.0,
            "render_strength": 0.0,
            "display_strength": 0.0,
            "score": candidate["score"],
            "crest_elevation_msl_m": candidate[
                "crest_elevation_msl_m"
            ],
            "display_latitude": candidate["latitude"],
            "display_longitude": candidate["longitude"],
            "display_bearing_degrees": candidate["bearing_degrees"],
            "crosswind_angle_degrees": None,
            "wind_eligible": False,
            "eligibility_message": "wind assessment pending",
            "state": "candidate",
            "confidence": 0.0,
            "candidate_age_seconds": 0.0,
            "missing_seconds": 0.0,
            "ineligible_seconds": 0.0,
            "blocked_seconds": 0.0,
            "blocked_downwind_m": float("inf"),
            "relocation_seconds": 0.0,
            "removing": False,
            "crossfade_remaining_seconds": 0.0,
        }

    def _expire_sources(
        self,
        latitude,
        longitude,
        elapsed_seconds,
    ):
        retained = []

        for source in self.regional_sources:
            if source.get("removing", False):
                source["crossfade_remaining_seconds"] -= elapsed_seconds
                if (
                    source["crossfade_remaining_seconds"] > 0.0
                    or source.get("render_strength", 0.0) > 0.001
                ):
                    retained.append(source)
            else:
                dist = self._distance(
                    latitude,
                    longitude,
                    source["latitude"],
                    source["longitude"],
                )
                if dist <= WAVE_REGIONAL_RETENTION_M:
                    retained.append(source)
                else:
                    self._begin_fade(source, revivable=False)
                    retained.append(source)

        self.regional_sources = retained

    # Environment gating -------------------------------------------------

    def _assess_environment(self, weather, elapsed_seconds=1.0):
        eligible, message, reason = self._evaluate_environment(weather)

        if eligible:
            self.environment_eligible = True
            self.environment_message = message
            self.environment_close_reason = None
            self.environment_close_category = None
            self.environment_close_seconds = 0.0
            return

        confirm_seconds = self._environment_confirm_seconds(reason)

        if self.environment_eligible and confirm_seconds > 0.0:
            # Confirmation is keyed on the reason category, not the
            # message text: spread and climb values change from sample
            # to sample, so keying on the full message would reset the
            # timer every tick and never close the gate.
            if self.environment_close_reason == reason:
                self.environment_close_seconds += max(0.0, elapsed_seconds)
            else:
                self.environment_close_reason = reason
                self.environment_close_seconds = 0.0

            if self.environment_close_seconds < confirm_seconds:
                # Keep the gate open and the last positive message while
                # the new reason is confirmed. A single weather sample or
                # an outlier in the wind window must not flash the wave.
                return

        self.environment_close_reason = None
        self.environment_close_seconds = 0.0
        self._close_environment(message, reason)

    def _environment_confirm_seconds(self, reason):
        if reason == "wind_history":
            # The history is refilling after a restart (weather step,
            # reposition, or a new ridge reference). Hold the gate for
            # the refill window instead of flashing "measuring wind"
            # for the whole of it; the source-level wind checks (speed
            # and crosswind angle) still apply meanwhile.
            return max(
                WAVE_ENVIRONMENT_CONFIRM_SECONDS,
                WAVE_WIND_MIN_HISTORY_SECONDS,
            )

        return WAVE_ENVIRONMENT_CONFIRM_SECONDS

    def _evaluate_environment(self, weather):
        if not weather.available:
            return False, "weather unavailable", "weather_unavailable"

        # Precipitation does not close the wave gate: lee waves coexist
        # with rain or snow, and precipitating storms over a range are a
        # classic wave setup. The cumulonimbus and convective-climb
        # checks below still gate genuinely stormy air.

        if any(
            cloud["type"] == "Cumulonimbus"
            and cloud["coverage_percent"] > 0.0
            for cloud in weather.cloud_layers
        ):
            return (
                False,
                "cumulonimbus present; wave gate closed",
                "cumulonimbus",
            )

        if weather.thermal_climb_mps > WAVE_MAX_CONVECTIVE_CLIMB_MPS:
            return (
                False,
                f"convective climb {weather.thermal_climb_mps:.1f} m/s; "
                "wave gate closed",
                "convective_climb",
            )

        history = weather.wave_wind_history
        if len(history) < 2:
            return self._steadiness_result(
                "collecting wind history", "wind_history"
            )

        history_seconds = (
            history[-1]["age_seconds"]
            - history[0]["age_seconds"]
        )
        if history_seconds < WAVE_WIND_MIN_HISTORY_SECONDS:
            return self._steadiness_result(
                f"wind history {history_seconds:.0f}/"
                f"{WAVE_WIND_MIN_HISTORY_SECONDS:.0f} s",
                "wind_history",
            )

        speeds = [sample["wind_speed_mps"] for sample in history]
        speed_range = self._robust_spread(speeds)
        if speed_range > WAVE_WIND_MAX_SPEED_RANGE_MPS:
            return self._steadiness_result(
                f"wind speed spread {speed_range:.1f} m/s; "
                f"limit {WAVE_WIND_MAX_SPEED_RANGE_MPS:.1f} m/s",
                "wind_speed_spread",
            )

        direction_spread = self._robust_direction_spread(
            [
                sample["wind_direction_degrees"]
                for sample in history
            ]
        )
        if direction_spread > WAVE_WIND_MAX_DIRECTION_SPREAD_DEGREES:
            return self._steadiness_result(
                f"wind direction spread {direction_spread:.0f} deg; "
                f"limit {WAVE_WIND_MAX_DIRECTION_SPREAD_DEGREES:.0f} deg",
                "wind_direction_spread",
            )

        return (
            True,
            f"steady wind {history_seconds:.0f} s; "
            f"speed spread {speed_range:.1f} m/s; "
            f"direction spread {direction_spread:.0f} deg",
            None,
        )

    def _close_environment(self, message, reason=None):
        self.environment_eligible = False
        self.environment_message = message
        self.environment_close_category = reason

    def _steadiness_result(self, message, reason):
        if self.reposition_grace_seconds > 0.0 and self.environment_eligible:
            return (
                True,
                f"{message}; held open after reposition for "
                f"{self.reposition_grace_seconds:.0f} s",
                None,
            )

        return False, message, reason

    def _direction_spread_degrees(self, directions):
        if not directions:
            return 0.0

        normalized = sorted(direction % 360.0 for direction in directions)
        if len(normalized) == 1:
            return 0.0

        largest_gap = max(
            normalized[index + 1] - normalized[index]
            for index in range(len(normalized) - 1)
        )
        largest_gap = max(
            largest_gap,
            normalized[0] + 360.0 - normalized[-1],
        )
        return 360.0 - largest_gap

    def _robust_spread(self, values):
        """Range that ignores the most extreme samples at each end."""
        ordered = sorted(values)

        if len(ordered) < WAVE_WIND_ROBUST_MIN_SAMPLES:
            return ordered[-1] - ordered[0]

        low = self._percentile(ordered, WAVE_WIND_ROBUST_FRACTION)
        high = self._percentile(
            ordered,
            1.0 - WAVE_WIND_ROBUST_FRACTION,
        )
        return high - low

    @staticmethod
    def _percentile(ordered, fraction):
        position = fraction * (len(ordered) - 1)
        lower = int(math.floor(position))
        upper = int(math.ceil(position))

        if lower == upper:
            return ordered[lower]

        weight = position - lower
        return (
            ordered[lower] * (1.0 - weight)
            + ordered[upper] * weight
        )

    def _robust_direction_spread(self, directions):
        """Smallest arc that holds the least extreme samples.

        A single brief veer, such as crossing a shear layer or a weather
        reload, is dropped instead of being treated as a direction trend.
        """
        if len(directions) < WAVE_WIND_ROBUST_MIN_SAMPLES:
            return self._direction_spread_degrees(directions)

        ordered = sorted(direction % 360.0 for direction in directions)
        count = max(
            2,
            int(
                math.ceil(
                    len(ordered)
                    * (1.0 - 2.0 * WAVE_WIND_ROBUST_FRACTION)
                )
            ),
        )
        wrapped = ordered + [direction + 360.0 for direction in ordered]

        return min(
            wrapped[start + count - 1] - wrapped[start]
            for start in range(len(ordered))
        )

    def _assess_source_groups(self):
        """Let short ridges that line up strengthen one another.

        A row of short ridges along the same crest line, as in the Alps,
        forces a wave much like one long ridge. Sources with the same
        orientation, side by side across the wind within a wavelength or
        so, are grouped and their spans added up for terrain strength.
        """
        sources = [
            source
            for source in self.regional_sources
            if not source.get("removing", False)
            and "span_m" in source
            and "mean_drop_m" in source
        ]
        unvisited = list(sources)

        while unvisited:
            group = [unvisited.pop()]
            queue = list(group)

            while queue:
                current = queue.pop()
                linked = [
                    other
                    for other in unvisited
                    if self._sources_line_up(current, other)
                ]

                for other in linked:
                    unvisited.remove(other)

                group.extend(linked)
                queue.extend(linked)

            group_span_m = sum(source["span_m"] for source in group)

            for source in group:
                source["group_span_m"] = group_span_m
                source["group_size"] = len(group)
                source["terrain_strength"] = self._terrain_strength(
                    source["mean_drop_m"],
                    group_span_m,
                )

    def _sources_line_up(self, first, second):
        if (
            self._axis_difference(
                first["bearing_degrees"],
                second["bearing_degrees"],
            )
            > WAVE_SOURCE_FOOTPRINT_AXIS_DIFFERENCE_DEGREES
        ):
            return False

        east = second["east_m"] - first["east_m"]
        north = second["north_m"] - first["north_m"]
        along_east, along_north = self._vector(
            first["bearing_degrees"],
            1.0,
        )
        along = east * along_east + north * along_north
        cross = east * along_north - north * along_east
        gap = abs(along) - (first["span_m"] + second["span_m"]) / 2.0

        return (
            abs(cross) <= WAVE_GROUP_MAX_CROSS_M
            and gap <= WAVE_GROUP_MAX_GAP_M
        )

    def _assess_source_eligibility(self):
        for source in self.regional_sources:
            self._set_source_eligibility(source)

    def _set_source_eligibility(self, source):
        # Hysteresis: an already-eligible source keeps eligibility
        # down to the drop thresholds, so wind samples oscillating
        # around the establishing thresholds cannot flap the source
        # (and the explainer's reason) every few seconds. The factor
        # is continuous at both crossings (zero at the floor either
        # way), so strength itself does not jump.
        was_eligible = bool(source.get("wind_eligible", False))
        source["strength"] = 0.0
        source["display_strength"] = 0.0

        if not self.environment_eligible:
            source["crosswind_angle_degrees"] = None
            source["wind_eligible"] = False
            source["eligibility_message"] = self.environment_message
            return

        if self.wind_to_bearing_degrees is None:
            source["crosswind_angle_degrees"] = None
            source["wind_eligible"] = False
            source["eligibility_message"] = "wind unavailable"
            return

        # Angle from the smoothed geometry wind (the wind the bands
        # are actually laid out along), not the raw sample, so a
        # sampler site switch cannot flap eligibility in one tick.
        crosswind_angle = self._axis_difference(
            self._geometry_wind_bearing(),
            source["bearing_degrees"],
        )
        source["crosswind_angle_degrees"] = crosswind_angle

        minimum_angle_degrees = (
            WAVE_MIN_CROSSWIND_ANGLE_DROP_DEGREES
            if was_eligible
            else WAVE_MIN_CROSSWIND_ANGLE_DEGREES
        )

        if crosswind_angle < minimum_angle_degrees:
            source["wind_eligible"] = False
            source["eligibility_message"] = (
                f"crosswind {crosswind_angle:.0f} deg; needs "
                f"{WAVE_MIN_CROSSWIND_ANGLE_DEGREES:.0f} deg"
            )
            return

        # Gate and strength use the component across this ridge, not the
        # total wind: an oblique wind that is fast overall but weak
        # across the crest forces only a weak wave.
        across_mps = self._eligibility_wind_speed_mps() * math.sin(
            math.radians(crosswind_angle)
        )
        minimum_mps = (
            WAVE_MIN_CROSSWIND_MPS_DROP
            if was_eligible
            else WAVE_MIN_CROSSWIND_MPS
        )

        if across_mps < minimum_mps:
            source["wind_eligible"] = False
            source["eligibility_message"] = (
                f"cross-ridge wind {across_mps:.1f} m/s; needs "
                f"{WAVE_MIN_CROSSWIND_MPS:.1f} m/s"
            )
            return

        strength = min(
            1.0,
            max(
                0.0,
                source["terrain_strength"]
                * self._wind_strength_factor(across_mps, minimum_mps),
            ),
        )
        source["strength"] = strength
        source["display_strength"] = strength
        source["wind_eligible"] = True
        source["eligibility_message"] = (
            f"eligible; crosswind {crosswind_angle:.0f} deg; "
            f"strength {strength:.2f}; {self.environment_message}"
        )

    def _update_render_strengths(self, elapsed_seconds):
        for source in self.regional_sources:
            target = 0.0

            if (
                source.get("state") == "active"
                and source.get("wind_eligible", False)
                and not source.get("removing", False)
            ):
                source["ineligible_seconds"] = 0.0
                target = source["strength"]
            elif source.get("state") == "active":
                source["ineligible_seconds"] += elapsed_seconds
                # Established sources hold longer through ineligible
                # stretches (scaled by how strongly they are currently
                # rendering). The exception is a genuinely stormy
                # environment closure (cumulonimbus / convective air),
                # which keeps only the base grace; measurement-driven
                # closures (wind spread/history, weather unavailable)
                # hold like an open gate, since the wave itself has
                # not been contradicted — only its wind measurement
                # has become unreliable for a while.
                grace_seconds = WAVE_SOURCE_INELIGIBLE_GRACE_SECONDS

                if self.environment_close_category not in (
                    "cumulonimbus",
                    "convective_climb",
                ):
                    grace_seconds += (
                        WAVE_SOURCE_INELIGIBLE_ESTABLISHED_GRACE_SECONDS
                        * source.get("render_strength", 0.0)
                    )

                if source["ineligible_seconds"] < grace_seconds:
                    target = source["render_strength"]

            if source.get("removing", False):
                target = 0.0

            transition_seconds = (
                WAVE_SOURCE_RENDER_FADE_IN_SECONDS
                if target > source["render_strength"]
                else WAVE_SOURCE_RENDER_FADE_OUT_SECONDS
            )
            alpha = self._transition_alpha(
                elapsed_seconds,
                transition_seconds,
            )
            source["render_strength"] += (
                target - source["render_strength"]
            ) * alpha
            source["render_strength"] = max(
                0.0,
                min(1.0, source["render_strength"]),
            )

    # Geometry -----------------------------------------------------------

    def _build_geometry(self, elapsed_seconds=0.0):
        self.wave_bands = []
        self.rotor_zones = []
        self.blocked_source_count = 0
        self._advance_band_spacing(elapsed_seconds)

        if not self.blocking_sorted:
            self.blocking_cells.sort(reverse=True)
            self.blocking_sorted = True

        planned = []

        for source in self.regional_sources:
            if source.get("state") not in ("active", "fading"):
                continue

            strength = source.get("render_strength", 0.0)
            if strength <= 0.001:
                continue

            source_geometry = {
                "east_m": source["east_m"],
                "north_m": source["north_m"],
                "bearing_degrees": source["bearing_degrees"],
                "strength": strength,
                "half_length_m": source["half_length_m"],
                "crest_shape": source.get("crest_shape"),
                # Raw high terrain plus the crest line of any other live
                # source downwind. The second handles a neighbouring
                # ridge of similar height, which the crest+150 m raw
                # threshold alone would let the train sail straight over:
                # that ridge breaks this train and forces its own lee
                # wave instead.
                "blockers": tuple(
                    self._blockers_above(
                        source.get("crest_elevation_msl_m")
                    )
                )
                + self._crest_blockers(source),
            }

            # A single newly scanned cell on the path to the first band
            # used to delete the whole wave in one tick, bypassing every
            # fade. First-band blocking therefore has to persist before
            # it suppresses geometry; until then the unblocked geometry
            # is kept, so a scan that slides a cell in and out cannot
            # flicker the lift. An established source (rendering at a
            # substantial share) gets the longer confirm: its blocking
            # cell may only have been probed late, while the pilot was
            # already flying into this wave.
            # Bands beyond a blocker are cut from the rebuilt geometry
            # at once (the wave cannot cross that terrain) but fade out
            # in place as ghosts (see `_smooth_zones`); bands *before*
            # the blocker are valid wave and are not faded for a
            # far-downwind blocker.
            first_blocked = self._first_band_blocked(source_geometry)
            blocked_m = self._blocked_downwind_m(source_geometry)

            if first_blocked:
                source["blocked_seconds"] = (
                    source.get("blocked_seconds", 0.0)
                    + max(0.0, elapsed_seconds)
                )
            else:
                source["blocked_seconds"] = 0.0

            confirm_seconds = (
                WAVE_BLOCKING_CONFIRM_SECONDS_ESTABLISHED
                if source.get("render_strength", 0.0) >= 0.3
                else WAVE_BLOCKING_CONFIRM_SECONDS
            )

            if first_blocked and (
                source["blocked_seconds"] < confirm_seconds
            ):
                effective_geometry = dict(source_geometry)
                effective_geometry["blockers"] = ()
                effective_geometry["blocked_downwind_m"] = float("inf")
            else:
                effective_geometry = source_geometry
                effective_geometry["blocked_downwind_m"] = blocked_m

            # Lenticular clouds are placed from the source, not from the
            # emitted bands, so they need the same cutoff: a train that
            # breaks on downwind terrain must not keep its clouds.
            source["blocked_downwind_m"] = effective_geometry[
                "blocked_downwind_m"
            ]
            planned.append((source, effective_geometry))

        # Second pass, once every source's cutoff is known: a crest near
        # a whole wavelength downwind of an upwind crest is re-forced by
        # the incoming train instead of merely replacing it (see
        # _upstream_reinforcement). Computing this after the first pass
        # lets the check use the upwind source's actual cutoff.
        geometries_by_id = {
            id(source): geometry for source, geometry in planned
        }

        for source, effective_geometry in planned:
            effective_geometry["upstream_contributions"] = (
                self._upstream_reinforcement(
                    source,
                    geometries_by_id,
                )
            )

            if not self._append_geometry(effective_geometry):
                self.blocked_source_count += 1

            self._append_rotor_zone(effective_geometry)

        # Ease the freshly built zones toward this tick's targets
        # from last tick's emitted zones (see `_smooth_zones`): discrete
        # switches in the rebuilt geometry glide instead of teleporting.
        snap_zones = not self._geometry_built
        self._geometry_built = True
        self.wave_bands, self._ghost_bands = self._smooth_zones(
            self.wave_bands,
            self._previous_bands,
            self._ghost_bands,
            elapsed_seconds,
            snap_zones,
        )
        self.rotor_zones, self._ghost_rotors = self._smooth_zones(
            self.rotor_zones,
            self._previous_rotors,
            self._ghost_rotors,
            elapsed_seconds,
            snap_zones,
        )
        self._previous_bands = [
            dict(band)
            for band in self.wave_bands
            if not band.get("_ghost")
        ]
        self._previous_rotors = [
            dict(zone)
            for zone in self.rotor_zones
            if not zone.get("_ghost")
        ]

        for zone in self.wave_bands:
            self._set_relative_center(zone)

        for zone in self.rotor_zones:
            self._set_relative_center(zone)

        self.display_strength = max(
            (band["strength"] for band in self.wave_bands),
            default=0.0,
        )

    def _smooth_zones(self, zones, previous, ghosts, elapsed_seconds, snap):
        """Ease rebuilt zones from last tick's emitted zones.

        Zones are matched to the previous tick's by kind and nearest
        centre (greedy, so true matches at ~0 distance claim first);
        centre, bearing, lengths and crest shape ease toward the new
        targets, so a merge winner flipping between two trains, a
        blocker appearing, or a ridge re-detection handing over new
        geometry glides over WAVE_BAND_TRANSITION_SECONDS instead of
        teleporting in one tick. Strength eases the same way (the
        render/blocked fades smooth most of it already; this closes
        reinforcement toggles), through a fade-in scale: zones with
        no predecessor grow in quickly over
        WAVE_BAND_FADE_IN_SECONDS, while predecessors with no
        successor fade out slowly in place as ghosts over
        WAVE_BAND_FADE_SECONDS (appended after merging, so they
        never corrupt the merged bands) — appearance is deliberately
        quicker than disappearance. The first build snaps, like
        spacing and the geometry wind.
        """
        elapsed_seconds = max(0.0, float(elapsed_seconds))

        active_ghosts = []

        for ghost in ghosts:
            ghost["_ghost_age_seconds"] += elapsed_seconds
            remaining = (
                1.0
                - ghost["_ghost_age_seconds"]
                / ghost.get(
                    "_ghost_duration_seconds", WAVE_BAND_FADE_SECONDS
                )
            )

            if remaining <= 0.0:
                continue

            ghost["strength"] = (
                ghost["_ghost_initial_strength"] * remaining
            )
            active_ghosts.append(ghost)

        if snap:
            for zone in zones:
                zone["_fade_in_scale"] = 1.0

            return zones + active_ghosts, active_ghosts

        alpha = self._transition_alpha(
            elapsed_seconds,
            WAVE_BAND_TRANSITION_SECONDS,
        )
        pairs = []

        for zone_index, zone in enumerate(zones):
            for previous_index, previous_zone in enumerate(previous):
                if zone.get("kind") != previous_zone.get("kind"):
                    continue

                if (
                    self._axis_difference(
                        zone["bearing_degrees"],
                        previous_zone["bearing_degrees"],
                    )
                    > 45.0
                ):
                    continue

                distance_m = math.hypot(
                    zone["center_east_m"]
                    - previous_zone["center_east_m"],
                    zone["center_north_m"]
                    - previous_zone["center_north_m"],
                )

                if distance_m <= WAVE_BAND_MATCH_DISTANCE_M:
                    pairs.append((distance_m, zone_index, previous_index))

        pairs.sort()
        used_zones = set()
        used_previous = set()
        matches = {}

        for _distance_m, zone_index, previous_index in pairs:
            if zone_index in used_zones or previous_index in used_previous:
                continue

            used_zones.add(zone_index)
            used_previous.add(previous_index)
            matches[zone_index] = previous_index

        fade_step = elapsed_seconds / WAVE_BAND_FADE_IN_SECONDS

        for zone_index, zone in enumerate(zones):
            previous_index = matches.get(zone_index)

            if previous_index is None:
                scale = min(1.0, fade_step)
                zone["_fade_in_scale"] = scale
                zone["strength"] *= scale
                continue

            previous_zone = previous[previous_index]
            zone["center_east_m"] = previous_zone["center_east_m"] + (
                zone["center_east_m"] - previous_zone["center_east_m"]
            ) * alpha
            zone["center_north_m"] = previous_zone["center_north_m"] + (
                zone["center_north_m"] - previous_zone["center_north_m"]
            ) * alpha

            turn = (
                (
                    zone["bearing_degrees"]
                    - previous_zone["bearing_degrees"]
                    + 180.0
                )
                % 360.0
            ) - 180.0
            zone["bearing_degrees"] = (
                previous_zone["bearing_degrees"] + turn * alpha
            ) % 360.0

            for key in ("half_length_m", "half_width_m"):
                if key in zone and key in previous_zone:
                    zone[key] = previous_zone[key] + (
                        zone[key] - previous_zone[key]
                    ) * alpha

            if "wind_east" in zone and "wind_east" in previous_zone:
                zone["wind_east"] = previous_zone["wind_east"] + (
                    zone["wind_east"] - previous_zone["wind_east"]
                ) * alpha
                zone["wind_north"] = previous_zone["wind_north"] + (
                    zone["wind_north"] - previous_zone["wind_north"]
                ) * alpha

            zone["shape"] = self._eased_shape(
                previous_zone.get("shape"),
                zone.get("shape"),
                alpha,
            )
            scale = min(
                1.0,
                float(previous_zone.get("_fade_in_scale", 1.0)) + fade_step,
            )
            zone["_fade_in_scale"] = scale
            # Strength eases too: a target strength can still step in
            # one tick (an upstream-reinforcement contribution toggling
            # with a blocker or a source appearing), and that step must
            # not read as the wave vanishing under the glider. The
            # render/blocked fades already smooth most changes; this
            # closes the remainder — asymmetrically, rising quickly
            # (a wave establishing) and falling slowly (a wave dying).
            target_strength = zone["strength"] * scale
            previous_strength = float(
                previous_zone.get("strength", target_strength)
            )
            strength_alpha = self._transition_alpha(
                elapsed_seconds,
                WAVE_BAND_STRENGTH_RISE_SECONDS
                if target_strength > previous_strength
                else WAVE_BAND_TRANSITION_SECONDS,
            )
            eased_strength = previous_strength + (
                target_strength - previous_strength
            ) * strength_alpha

            if abs(target_strength - eased_strength) < 0.001:
                eased_strength = target_strength

            zone["strength"] = eased_strength

        for previous_index, previous_zone in enumerate(previous):
            if previous_index in used_previous:
                continue

            initial_strength = float(previous_zone.get("strength", 0.0))
            # Stronger ghosts fade slower: a full-strength band takes
            # the plain fade plus the established extension.
            duration_seconds = (
                WAVE_BAND_FADE_SECONDS
                + WAVE_BAND_FADE_ESTABLISHED_SECONDS * initial_strength
            )
            remaining = 1.0 - (elapsed_seconds / duration_seconds)

            if initial_strength <= 0.0 or remaining <= 0.0:
                continue

            ghost = dict(previous_zone)
            ghost["_ghost"] = True
            ghost["_ghost_age_seconds"] = elapsed_seconds
            ghost["_ghost_initial_strength"] = initial_strength
            ghost["_ghost_duration_seconds"] = duration_seconds
            ghost["strength"] = initial_strength * remaining
            active_ghosts.append(ghost)

        return zones + active_ghosts, active_ghosts

    def _eased_shape(self, previous_shape, target_shape, alpha):
        """Previous crest shape eased toward the target's stations.

        The target is resampled at the previous stations' along
        positions, so a shape whose station count changed (a longer
        or shorter crest segment) still glides instead of snapping.
        """
        if not previous_shape or not target_shape:
            return target_shape

        resampled = self._shape_at_alongs(
            target_shape,
            [station[0] for station in previous_shape],
        )

        return tuple(
            (
                along_m,
                cross_m + (target_cross_m - cross_m) * alpha,
                width_factor
                + (target_width_factor - width_factor) * alpha,
            )
            for (along_m, cross_m, width_factor), (
                _along_m,
                target_cross_m,
                target_width_factor,
            ) in zip(previous_shape, resampled)
        )

    @staticmethod
    def _shape_at_alongs(shape, alongs_m):
        """Crest shape stations resampled at the given along positions."""
        stations = sorted(shape, key=lambda station: station[0])
        resampled = []

        for along_m in alongs_m:
            if along_m <= stations[0][0]:
                resampled.append(
                    (along_m, stations[0][1], stations[0][2])
                )
                continue

            if along_m >= stations[-1][0]:
                resampled.append(
                    (along_m, stations[-1][1], stations[-1][2])
                )
                continue

            for first, second in zip(stations, stations[1:]):
                if first[0] <= along_m <= second[0]:
                    span = second[0] - first[0]
                    fraction = (
                        0.0 if span <= 0.0 else (along_m - first[0]) / span
                    )
                    resampled.append(
                        (
                            along_m,
                            first[1]
                            + (second[1] - first[1]) * fraction,
                            first[2]
                            + (second[2] - first[2]) * fraction,
                        )
                    )
                    break

        return resampled

    def _advance_band_spacing(self, elapsed_seconds):
        """Ease the geometry spacing toward the wind-derived target.

        Band centres sit at multiples of the spacing, so an unsmoothed
        wind change teleports the far bands. The first build takes the
        target as-is (no startup lag); `_band_spacing` itself stays the
        instantaneous target used for detection-time span scaling.
        """
        target = self._band_spacing()

        if self._smoothed_band_spacing_m is None:
            self._smoothed_band_spacing_m = target
        else:
            alpha = self._transition_alpha(
                max(0.0, float(elapsed_seconds)),
                WAVE_BAND_SPACING_TRANSITION_SECONDS,
            )
            self._smoothed_band_spacing_m += (
                target - self._smoothed_band_spacing_m
            ) * alpha

        self.band_spacing_m = self._smoothed_band_spacing_m

        # The bearing the bands are laid out along eases the same way:
        # centres sit at multiples of the spacing along the wind, so a
        # sampled direction jump (region step, sampler switching site)
        # would otherwise teleport the zones under the glider in a tick.
        if self.wind_to_bearing_degrees is None:
            # Keep the last bearing: resetting it would snap the
            # zones to the returning wind in one tick.
            pass
        elif self._smoothed_geometry_wind_degrees is None:
            self._smoothed_geometry_wind_degrees = (
                self.wind_to_bearing_degrees
            )
        else:
            alpha = self._transition_alpha(
                max(0.0, float(elapsed_seconds)),
                WAVE_GEOMETRY_WIND_TRANSITION_SECONDS,
            )
            turn = (
                (
                    self.wind_to_bearing_degrees
                    - self._smoothed_geometry_wind_degrees
                    + 180.0
                )
                % 360.0
            ) - 180.0
            self._smoothed_geometry_wind_degrees = (
                self._smoothed_geometry_wind_degrees + turn * alpha
            ) % 360.0

        # Eligibility strength uses the same smoothed wind (speed
        # here), so a sampler switching site (reference/proxy/aircraft)
        # cannot step a source's strength or eligibility in one tick.
        if self._smoothed_wind_speed_mps is None:
            self._smoothed_wind_speed_mps = self.wind_speed_mps
        else:
            alpha = self._transition_alpha(
                max(0.0, float(elapsed_seconds)),
                WAVE_GEOMETRY_WIND_TRANSITION_SECONDS,
            )
            self._smoothed_wind_speed_mps += (
                self.wind_speed_mps - self._smoothed_wind_speed_mps
            ) * alpha

        return self.band_spacing_m

    def _eligibility_wind_speed_mps(self):
        """Smoothed wind speed for eligibility (raw before first build)."""
        if self._smoothed_wind_speed_mps is not None:
            return self._smoothed_wind_speed_mps

        return self.wind_speed_mps

    def _geometry_wind_bearing(self):
        """Wind bearing band centres are laid out along (smoothed)."""
        if self._smoothed_geometry_wind_degrees is not None:
            return self._smoothed_geometry_wind_degrees

        return self.wind_to_bearing_degrees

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

    def _band_spacing(self):
        """Half wavelength; lee wavelength grows with wind speed."""
        fraction = (self.wind_speed_mps - WAVE_MIN_CROSSWIND_MPS) / max(
            1.0,
            WAVE_STRONG_CROSSWIND_MPS - WAVE_MIN_CROSSWIND_MPS,
        )
        fraction = max(0.0, min(1.0, fraction))

        return WAVE_BAND_SPACING_MIN_M + fraction * (
            WAVE_BAND_SPACING_MAX_M - WAVE_BAND_SPACING_MIN_M
        )

    def lenticular_distances(self):
        """Downwind distances of the first two clouds from the source.

        Clouds sit on the wave crest, a quarter wavelength downwind of
        each lift band centre.
        """
        spacing = self.band_spacing_m

        return (
            spacing * 1.5,
            spacing * 3.5,
        )

    def _set_relative_center(self, zone):
        zone["center_relative_east_m"] = (
            zone["center_east_m"] - self.aircraft_east_m
        )
        zone["center_relative_north_m"] = (
            zone["center_north_m"] - self.aircraft_north_m
        )

    def _first_band_blocked(self, geometry):
        """Whether terrain already blocks the first (primary) lift band."""
        if (
            self.wind_to_bearing_degrees is None
            or not geometry.get("blockers")
        ):
            return False

        wind_east, wind_north = self._vector(
            self._geometry_wind_bearing(),
            1.0,
        )
        spacing = self.band_spacing_m

        return self._corridor_blocked_by_terrain(
            geometry,
            geometry["east_m"] + wind_east * spacing,
            geometry["north_m"] + wind_north * spacing,
            spacing * WAVE_BAND_HALF_WIDTH_FRACTION,
            geometry["blockers"],
        )

    def _band_strength(self, geometry, index):
        """Band/rotor strength, including upstream re-forcing.

        A re-forcing contribution is the upwind train's strength at the
        corresponding band ``index + offset`` bands further on, which
        decays by the same per-wavelength factor from its value at this
        source's first band. Contributions past the emitted train
        (``WAVE_BAND_COUNT`` bands) do not exist. The total is capped
        at the single-ridge envelope (``WAVE_REINFORCED_STRENGTH_MAX``).
        """
        decay = WAVE_PRIMARY_DECAY_FACTOR ** (index // 2)
        strength = geometry["strength"] * decay

        for offset, first_strength in geometry.get(
            "upstream_contributions", ()
        ):
            if index + offset < WAVE_BAND_COUNT:
                strength += first_strength * decay

        return min(WAVE_REINFORCED_STRENGTH_MAX, strength)

    def _append_geometry(self, geometry):
        if self.wind_to_bearing_degrees is None:
            return False

        wind_east, wind_north = self._vector(
            self._geometry_wind_bearing(),
            1.0,
        )
        emitted = 0
        spacing = self.band_spacing_m
        half_width_m = spacing * WAVE_BAND_HALF_WIDTH_FRACTION
        shape = self._band_shape(
            geometry.get("crest_shape"),
            geometry["half_length_m"],
        )

        for index in range(WAVE_BAND_COUNT):
            distance_m = spacing * (index + 1)

            center_east_m = geometry["east_m"] + wind_east * distance_m
            center_north_m = geometry["north_m"] + wind_north * distance_m
            bearing_degrees = geometry["bearing_degrees"]

            if self._corridor_blocked_by_terrain(
                geometry,
                center_east_m,
                center_north_m,
                half_width_m,
                geometry["blockers"],
            ):
                break

            self._add_or_merge_band(
                {
                    "kind": (
                        "Lift"
                        if index % 2 == 0
                        else "Sink"
                    ),
                    "strength": self._band_strength(geometry, index),
                    "center_east_m": center_east_m,
                    "center_north_m": center_north_m,
                    "bearing_degrees": bearing_degrees,
                    "half_length_m": geometry["half_length_m"],
                    "half_width_m": half_width_m,
                    "shape": shape,
                }
            )
            emitted += 1

        return emitted > 0

    def _append_rotor_zone(self, geometry):
        if self.wind_to_bearing_degrees is None:
            return

        wind_east, wind_north = self._vector(
            self._geometry_wind_bearing(),
            1.0,
        )
        spacing = self.band_spacing_m
        half_width_m = spacing * WAVE_ROTOR_HALF_WIDTH_FRACTION
        shape = self._band_shape(
            geometry.get("crest_shape"),
            geometry["half_length_m"],
        )

        # One rotor under each lift band's wave crest.
        for index in range(0, WAVE_BAND_COUNT, 2):
            distance_m = spacing * (index + 1.5)
            center_east_m = geometry["east_m"] + wind_east * distance_m
            center_north_m = geometry["north_m"] + wind_north * distance_m
            bearing_degrees = geometry["bearing_degrees"]

            if self._corridor_blocked_by_terrain(
                geometry,
                center_east_m,
                center_north_m,
                half_width_m,
                geometry["blockers"],
            ):
                break

            self._add_or_merge_rotor_zone(
                {
                    "kind": "Rotor",
                    "strength": self._band_strength(geometry, index),
                    "center_east_m": center_east_m,
                    "center_north_m": center_north_m,
                    "bearing_degrees": bearing_degrees,
                    "wind_east": wind_east,
                    "wind_north": wind_north,
                    "half_length_m": geometry["half_length_m"],
                    "half_width_m": half_width_m,
                    "shape": shape,
                }
            )

    def _add_or_merge_rotor_zone(self, zone):
        for existing in self.rotor_zones:
            if (
                self._axis_difference(
                    existing["bearing_degrees"],
                    zone["bearing_degrees"],
                )
                > WAVE_BAND_MERGE_AXIS_DIFFERENCE_DEGREES
            ):
                continue

            east = (
                zone["center_east_m"]
                - existing["center_east_m"]
            )
            north = (
                zone["center_north_m"]
                - existing["center_north_m"]
            )
            along_east, along_north = self._vector(
                existing["bearing_degrees"],
                1.0,
            )
            cross_east, cross_north = self._vector(
                existing["bearing_degrees"] + 90.0,
                1.0,
            )

            along_overlap = (
                abs(east * along_east + north * along_north)
                <= existing["half_length_m"]
                + zone["half_length_m"]
                + WAVE_BAND_MERGE_ALONG_MARGIN_M
            )
            cross_overlap = (
                abs(east * cross_east + north * cross_north)
                <= existing["half_width_m"]
                + zone["half_width_m"]
                + WAVE_BAND_MERGE_CROSS_MARGIN_M
            )

            if along_overlap and cross_overlap:
                if zone["strength"] > existing["strength"]:
                    existing.update(zone)
                return

        self.rotor_zones.append(zone)

    def _blockers_above(self, crest_elevation_msl_m):
        if crest_elevation_msl_m is None or not self.blocking_cells:
            return ()

        threshold = crest_elevation_msl_m + WAVE_BLOCKING_ABOVE_CREST_M

        count = bisect.bisect_right(
            self.blocking_cells,
            -threshold,
            key=lambda cell: -cell[0],
        )

        return self.blocking_cells[:count]

    def _crest_blockers(self, source):
        """Points along another live crest lying downwind of this source.

        A neighbouring ridge breaks the train even when it is not higher
        than this crest (see ``_blockers_above``): the wave ends at its
        crest line and that ridge forces its own lee wave beyond it.
        Only active sources count -- a fading source is typically a
        duplicate detection of a crest already kept, and a candidate is
        not a confirmed feature yet.
        """
        if self.wind_to_bearing_degrees is None:
            return ()

        wind_east, wind_north = self._vector(
            self.wind_to_bearing_degrees,
            1.0,
        )
        along_east, along_north = self._vector(
            source["bearing_degrees"],
            1.0,
        )
        source_id = source.get("source_id")
        blockers = []

        for other in self.regional_sources:
            if other is source or (
                source_id is not None
                and other.get("source_id") == source_id
            ):
                continue

            if other.get("state") != "active":
                continue

            if (
                self._axis_difference(
                    source["bearing_degrees"],
                    other["bearing_degrees"],
                )
                > WAVE_SOURCE_FOOTPRINT_AXIS_DIFFERENCE_DEGREES
            ):
                continue

            east = other["east_m"] - source["east_m"]
            north = other["north_m"] - source["north_m"]
            downwind_m = east * wind_east + north * wind_north

            if downwind_m <= WAVE_SOURCE_FOOTPRINT_CROSS_RIDGE_M:
                continue

            along_m = east * along_east + north * along_north

            if abs(along_m) > (
                source.get("half_length_m", 0.0)
                + other.get("half_length_m", 0.0)
            ):
                continue

            other_east, other_north = self._vector(
                other["bearing_degrees"],
                1.0,
            )
            steps = int(
                other.get("half_length_m", 0.0)
                / WAVE_REGIONAL_SPACING_M
            )

            for step in range(-steps, steps + 1):
                offset_m = step * WAVE_REGIONAL_SPACING_M
                blockers.append(
                    (
                        float("inf"),
                        other["east_m"] + offset_m * other_east,
                        other["north_m"] + offset_m * other_north,
                    )
                )

        return tuple(blockers)

    def _upstream_reinforcement(self, source, geometries_by_id):
        """Upstream wave handed over to this crest, in band spacings.

        A train still breaks at a downstream crest (see
        ``_crest_blockers``) -- it does not sail through untouched, and
        the upwind source keeps its cutoff, so no duplicate bands or
        lenticulars appear beyond the crest. But when that crest lies
        near a whole number of wavelengths downwind, the incoming wave
        and the wave the crest forces itself are in phase: in reality
        the crest re-forces the wave rather than destroying it, with
        the two contributions adding. This returns that addition for
        ``_band_strength`` to apply, as ``(band offset, strength at
        this source's first band)`` pairs, one per qualifying upwind
        source.

        Phase is the cosine of the offset from the nearest whole
        number of wavelengths, so the addition tapers to nothing a
        quarter wavelength off phase and is clamped there: an
        out-of-phase crest keeps the plain break-and-replace
        behaviour, with no cancellation modelled. The contributing
        train must actually break at this crest (its recorded cutoff
        lies within a band spacing of the separation); a train cut
        off by nearer terrain never reaches this ridge to re-force
        it. Only the direct upwind contribution counts -- a train
        re-forced further upwind is not relayed, which keeps this
        conservative.
        """
        if (
            source.get("state") != "active"
            or self.wind_to_bearing_degrees is None
        ):
            return ()

        wind_east, wind_north = self._vector(
            self.wind_to_bearing_degrees,
            1.0,
        )
        along_east, along_north = self._vector(
            source["bearing_degrees"],
            1.0,
        )
        spacing = self.band_spacing_m
        wavelength_m = 2.0 * spacing
        source_id = source.get("source_id")
        contributions = []

        for other in self.regional_sources:
            if other is source or (
                source_id is not None
                and other.get("source_id") == source_id
            ):
                continue

            if other.get("state") != "active":
                continue

            other_geometry = geometries_by_id.get(id(other))

            if other_geometry is None:
                continue

            if (
                self._axis_difference(
                    source["bearing_degrees"],
                    other["bearing_degrees"],
                )
                > WAVE_SOURCE_FOOTPRINT_AXIS_DIFFERENCE_DEGREES
            ):
                continue

            east = source["east_m"] - other["east_m"]
            north = source["north_m"] - other["north_m"]
            separation_m = east * wind_east + north * wind_north

            if separation_m <= WAVE_SOURCE_FOOTPRINT_CROSS_RIDGE_M:
                continue

            along_m = east * along_east + north * along_north

            if abs(along_m) > (
                source.get("half_length_m", 0.0)
                + other.get("half_length_m", 0.0)
            ):
                continue

            cycles = round(separation_m / wavelength_m)

            if cycles < 1:
                continue

            offset_m = separation_m - cycles * wavelength_m
            phase_factor = math.cos(math.pi * offset_m / spacing)

            if phase_factor <= 0.0:
                continue

            blocked_m = other_geometry.get(
                "blocked_downwind_m", float("inf")
            )

            if not (
                separation_m - spacing
                <= blocked_m
                <= separation_m + spacing
            ):
                continue

            band_offset = 2 * cycles

            if band_offset >= WAVE_BAND_COUNT:
                continue

            first_strength = (
                other_geometry["strength"]
                * WAVE_PRIMARY_DECAY_FACTOR**cycles
                * phase_factor
            )

            if first_strength > 0.0:
                contributions.append((band_offset, first_strength))

        return tuple(contributions)

    def _blocked_downwind_m(self, geometry):
        """Wind-direction distance of the first blocker in the corridor.

        ``inf`` when nothing in the corridor breaks the train. Used to
        keep lenticular clouds on the same side of the blocker as the
        bands: clouds sit between bands, where a footprint check alone
        would miss a ridge in the gap.
        """
        if (
            self.wind_to_bearing_degrees is None
            or not geometry.get("blockers")
        ):
            return float("inf")

        wind_east, wind_north = self._vector(
            self._geometry_wind_bearing(),
            1.0,
        )
        along_east, along_north = self._vector(
            geometry["bearing_degrees"],
            1.0,
        )
        cross_east, cross_north = self._vector(
            geometry["bearing_degrees"] + 90.0,
            1.0,
        )
        spacing = self.band_spacing_m
        half_width_m = spacing * WAVE_BAND_HALF_WIDTH_FRACTION
        half_length_m = geometry["half_length_m"]

        # Corridor to the far edge of the last band. The cross axis is
        # undirected (a ridge bearing may point either way along the
        # ridge), so the interval runs from the crest line (0) to the
        # signed far edge, whichever side the wind blows towards.
        distance_m = spacing * WAVE_BAND_COUNT
        center_east = wind_east * distance_m
        center_north = wind_north * distance_m
        center_along = center_east * along_east + center_north * along_north
        center_cross = center_east * cross_east + center_north * cross_north
        far_cross = center_cross + (
            half_width_m if center_cross >= 0.0 else -half_width_m
        )
        cross_low = min(0.0, far_cross)
        cross_high = max(0.0, far_cross)
        along_low = min(-half_length_m, center_along - half_length_m)
        along_high = max(half_length_m, center_along + half_length_m)

        nearest_m = float("inf")

        for _, east, north in geometry["blockers"]:
            relative_east = east - geometry["east_m"]
            relative_north = north - geometry["north_m"]
            along_m = (
                relative_east * along_east
                + relative_north * along_north
            )

            if not along_low <= along_m <= along_high:
                continue

            cross_m = (
                relative_east * cross_east
                + relative_north * cross_north
            )

            if not cross_low <= cross_m <= cross_high:
                continue

            downwind_m = (
                relative_east * wind_east
                + relative_north * wind_north
            )

            if 0.0 < downwind_m < nearest_m:
                nearest_m = downwind_m

        return nearest_m

    def _corridor_blocked_by_terrain(
        self,
        geometry,
        center_east_m,
        center_north_m,
        half_width_m,
        blockers,
    ):
        """Whether a blocker lies on the path from crest to this zone.

        Checking only the zone's own footprint let the train pass
        straight over a ridge that fell between the crest and the first
        band, or in the gap between two bands. The corridor instead
        spans the source segment up to the target zone's far edge; its
        along-ridge range widens to cover both segments when the wind
        is oblique to the ridge and the zone drifts along it.
        """
        if not blockers:
            return False

        along_east, along_north = self._vector(
            geometry["bearing_degrees"],
            1.0,
        )
        cross_east, cross_north = self._vector(
            geometry["bearing_degrees"] + 90.0,
            1.0,
        )
        half_length_m = geometry["half_length_m"]
        relative_center_east = center_east_m - geometry["east_m"]
        relative_center_north = center_north_m - geometry["north_m"]
        center_along = (
            relative_center_east * along_east
            + relative_center_north * along_north
        )
        center_cross = (
            relative_center_east * cross_east
            + relative_center_north * cross_north
        )
        far_cross = center_cross + (
            half_width_m if center_cross >= 0.0 else -half_width_m
        )
        cross_low = min(0.0, far_cross)
        cross_high = max(0.0, far_cross)
        along_low = min(-half_length_m, center_along - half_length_m)
        along_high = max(half_length_m, center_along + half_length_m)

        for _, east, north in blockers:
            relative_east = east - geometry["east_m"]
            relative_north = north - geometry["north_m"]
            along_m = (
                relative_east * along_east
                + relative_north * along_north
            )

            if not along_low <= along_m <= along_high:
                continue

            cross_m = (
                relative_east * cross_east
                + relative_north * cross_north
            )

            if cross_low <= cross_m <= cross_high:
                return True

        return False

    def _add_or_merge_band(self, band):
        for existing in self.wave_bands:
            if (
                existing["kind"] != band["kind"]
                or self._axis_difference(
                    existing["bearing_degrees"],
                    band["bearing_degrees"],
                )
                > WAVE_BAND_MERGE_AXIS_DIFFERENCE_DEGREES
            ):
                if self._bands_intersect(existing, band):
                    if band["strength"] > existing["strength"]:
                        existing.update(band)

                    return

                continue

            east = (
                band["center_east_m"]
                - existing["center_east_m"]
            )
            north = (
                band["center_north_m"]
                - existing["center_north_m"]
            )

            along_east, along_north = self._vector(
                existing["bearing_degrees"],
                1.0,
            )
            cross_east, cross_north = self._vector(
                existing["bearing_degrees"] + 90.0,
                1.0,
            )

            along_overlap = (
                abs(east * along_east + north * along_north)
                <= existing["half_length_m"]
                + band["half_length_m"]
                + WAVE_BAND_MERGE_ALONG_MARGIN_M
            )
            cross_overlap = (
                abs(east * cross_east + north * cross_north)
                <= existing["half_width_m"]
                + band["half_width_m"]
                + WAVE_BAND_MERGE_CROSS_MARGIN_M
            )

            if along_overlap and cross_overlap:
                if band["strength"] > existing["strength"]:
                    existing.update(band)
                return

        self.wave_bands.append(band)

    def _bands_intersect(self, first, second):
        east = (
            second["center_east_m"]
            - first["center_east_m"]
        )
        north = (
            second["center_north_m"]
            - first["center_north_m"]
        )

        for band in (first, second):
            for offset_degrees in (0.0, 90.0):
                axis_east, axis_north = self._vector(
                    band["bearing_degrees"] + offset_degrees,
                    1.0,
                )
                separation = abs(
                    east * axis_east + north * axis_north
                )

                if separation > (
                    self._extent_on_axis(
                        first,
                        axis_east,
                        axis_north,
                    )
                    + self._extent_on_axis(
                        second,
                        axis_east,
                        axis_north,
                    )
                ):
                    return False

        return True

    def _extent_on_axis(self, band, axis_east, axis_north):
        along_east, along_north = self._vector(
            band["bearing_degrees"],
            1.0,
        )
        cross_east, cross_north = self._vector(
            band["bearing_degrees"] + 90.0,
            1.0,
        )

        return (
            band["half_length_m"]
            * abs(along_east * axis_east + along_north * axis_north)
            + band["half_width_m"]
            * abs(cross_east * axis_east + cross_north * axis_north)
        )

    # Cell views ---------------------------------------------------------

    def _rebuild_cell_views(self):
        self.scan_visual_cells = []
        self.scan_visual_by_key = {}
        self.blocking_cells = []

        for key in self.regional_keys:
            cell = self.regional_cells[key]
            view = {
                "east_m": cell["east_m"],
                "north_m": cell["north_m"],
                "attempted": cell["attempted"],
                "valid": self._dry(cell),
            }
            self.scan_visual_cells.append(view)
            self.scan_visual_by_key[key] = view

        # Blockers come from every sampled cell still retained, not only
        # the current scan window: retained cells reach twice as far
        # (see _extend_regional_scan), and a ridge just outside the
        # +-10 km window was silently dropped from blocking even though
        # its terrain was already known.
        for cell in self.regional_cells.values():
            if self._dry(cell):
                self.blocking_cells.append(
                    (
                        cell["sample"]["elevation_msl_m"],
                        cell["east_m"],
                        cell["north_m"],
                    )
                )

        self.blocking_cells.sort(reverse=True)
        self.blocking_sorted = True

    def _record_probed_cell(self, key, cell):
        view = self.scan_visual_by_key.get(key)

        if view is None:
            return

        # A missed probe that will be retried is not "attempted" yet;
        # the scan must not complete around a hole that is still filling.
        view["attempted"] = bool(cell.get("attempted", True))
        view["valid"] = self._dry(cell)

        if view["valid"]:
            self.blocking_cells.append(
                (
                    cell["sample"]["elevation_msl_m"],
                    cell["east_m"],
                    cell["north_m"],
                )
            )
            self.blocking_sorted = False

    def _set_wind(self, weather):
        if not weather.available:
            # Keep the last wind for a moment. A single missed weather
            # sample must not blank the geometry or raise a TypeError in
            # the band builder.
            if self.last_wind_to_bearing_degrees is not None:
                self.wind_to_bearing_degrees = (
                    self.last_wind_to_bearing_degrees
                )
                self.wind_speed_mps = self.last_wind_speed_mps
                self.wind_sample_label = f"{self.last_wind_sample_label} (held)"
            else:
                self.wind_to_bearing_degrees = None
                self.wind_speed_mps = 0.0
                self.wind_sample_label = "Unavailable"
            return

        sample = self._wind_sample(weather, "Wave reference")

        if (
            sample is None
            and self.last_wind_to_bearing_degrees is not None
            and self.last_wind_sample_label.startswith("Wave reference")
        ):
            # The ridge-reference query missed this round. Hold the last
            # reference wind instead of silently switching the geometry
            # to the moving ridge proxy or the aircraft wind, either of
            # which can jump the bands by a different height/location.
            # (Only when the held wind really came from the reference:
            # holding a stale proxy wind over a fresh proxy sample would
            # never recover.)
            self.wind_to_bearing_degrees = (
                self.last_wind_to_bearing_degrees
            )
            self.wind_speed_mps = self.last_wind_speed_mps
            self.wind_sample_label = f"{self.last_wind_sample_label} (held)"
            return

        if sample is None:
            sample = self._wind_sample(weather, "Ridge proxy")

        if sample is None:
            self.wind_speed_mps = weather.wind_speed_mps
            direction = weather.wind_direction_degrees
            self.wind_sample_label = "Aircraft fallback"
        else:
            self.wind_speed_mps = sample["wind_speed_mps"]
            direction = sample["wind_direction_degrees"]
            self.wind_sample_label = sample["label"]

        self.wind_to_bearing_degrees = (
            direction + 180.0
        ) % 360.0
        self.last_wind_to_bearing_degrees = self.wind_to_bearing_degrees
        self.last_wind_speed_mps = self.wind_speed_mps
        self.last_wind_sample_label = self.wind_sample_label

    @staticmethod
    def _wind_sample(weather, label):
        return next(
            (
                item
                for item in weather.vertical_wind_samples
                if item["label"] == label
            ),
            None,
        )

    def _update_wave_reference(self, weather):
        """Point the weather sampler at the strongest known ridge.

        The sample keeps coming from the same ridge whether the glider is
        inside the wave or still far outside it, so entering the wave no
        longer changes the wind the wave is judged by.
        """
        reference = self._choose_wave_reference()
        previous = self.wave_reference
        self.wave_reference = reference
        weather.wave_reference = reference

        if reference is None:
            self.wave_reference_source_id = None
            return

        if (
            previous is None
            or self._wave_reference_moved(previous, reference)
        ):
            # A different or relocated ridge means a fresh wind history
            # there. Hold the steadiness gate open while it fills, like a
            # reposition. The wind speed and direction checks still apply.
            self.reposition_grace_seconds = max(
                self.reposition_grace_seconds,
                WAVE_REPOSITION_GRACE_SECONDS,
            )

        self.wave_reference_source_id = reference["source_id"]

    def _wave_reference_moved(self, first, second):
        if first["source_id"] != second["source_id"]:
            return True

        if (
            abs(
                first["altitude_msl_m"]
                - second["altitude_msl_m"]
            )
            > WAVE_WIND_REFERENCE_ALTITUDE_TOLERANCE_M
        ):
            return True

        return self._distance(
            first["latitude"],
            first["longitude"],
            second["latitude"],
            second["longitude"],
        ) > WAVE_WIND_REFERENCE_DISTANCE_TOLERANCE_M

    def _choose_wave_reference(self):
        sources = [
            source
            for source in self.regional_sources
            if not source.get("removing", False)
            and source.get("crest_elevation_msl_m") is not None
        ]

        if not sources:
            return None

        sources.sort(
            key=lambda source: (
                source.get("state") == "active",
                source.get("score", 0.0),
            ),
            reverse=True,
        )
        best = sources[0]
        current = next(
            (
                source
                for source in sources
                if source["source_id"]
                == self.wave_reference_source_id
            ),
            None,
        )

        # Stay with the ridge already being measured until another one is
        # clearly stronger, so the history does not hop between ridges.
        if (
            current is not None
            and current.get("score", 0.0)
            >= 0.6 * best.get("score", 0.0)
        ):
            best = current

        return {
            "source_id": best["source_id"],
            "latitude": best.get(
                "target_latitude",
                best["latitude"],
            ),
            "longitude": best.get(
                "target_longitude",
                best["longitude"],
            ),
            "altitude_msl_m": (
                best["crest_elevation_msl_m"]
                + RIDGE_TOP_PROXY_AGL_M
            ),
        }

    # Geodesy ------------------------------------------------------------

    def _index(self, latitude, longitude, spacing):
        east, north = self._relative(
            self.reference_latitude,
            self.reference_longitude,
            latitude,
            longitude,
        )

        return round(east / spacing), round(north / spacing)

    def _location(self, x_index, y_index, spacing):
        return self._offset(
            self.reference_latitude,
            self.reference_longitude,
            x_index * spacing,
            y_index * spacing,
        )

    def _dry(self, cell):
        return (
            cell is not None
            and cell["sample"] is not None
            and not cell["sample"]["is_wet"]
        )

    def _offset(self, latitude, longitude, east_m, north_m):
        return (
            latitude
            + math.degrees(north_m / self.EARTH_RADIUS_M),
            longitude
            + math.degrees(
                east_m
                / (
                    self.EARTH_RADIUS_M
                    * math.cos(math.radians(latitude))
                )
            ),
        )

    def _relative(
        self,
        latitude_a,
        longitude_a,
        latitude_b,
        longitude_b,
    ):
        return (
            math.radians(longitude_b - longitude_a)
            * self.EARTH_RADIUS_M
            * math.cos(math.radians(latitude_a)),
            math.radians(latitude_b - latitude_a)
            * self.EARTH_RADIUS_M,
        )

    def _distance(
        self,
        latitude_a,
        longitude_a,
        latitude_b,
        longitude_b,
    ):
        return math.hypot(
            *self._relative(
                latitude_a,
                longitude_a,
                latitude_b,
                longitude_b,
            )
        )

    def _bearing(self, east, north):
        return (
            math.degrees(math.atan2(east, north))
            + 360.0
        ) % 360.0

    def _vector(self, bearing_degrees, distance_m):
        bearing = math.radians(bearing_degrees)

        return (
            distance_m * math.sin(bearing),
            distance_m * math.cos(bearing),
        )

    def _axis_difference(self, first, second):
        return abs(
            ((first - second + 90.0) % 180.0) - 90.0
        )

    def _valid(self, latitude, longitude):
        return (
            -90.0 <= latitude <= 90.0
            and -180.0 <= longitude <= 180.0
        )