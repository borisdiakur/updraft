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
        self.rotor_zone = None
        self.wind_to_bearing_degrees = None
        self.wind_speed_mps = 0.0
        self.wind_sample_label = "Unavailable"
        self.environment_eligible = False
        self.environment_message = "weather assessment pending"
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
        self._assess_environment(weather)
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
        self._build_geometry()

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

        if agl_m < WAVE_ALTITUDE_MINIMUM_AGL_M:
            low_factor = max(
                0.20,
                agl_m / max(1.0, WAVE_ALTITUDE_MINIMUM_AGL_M),
            )
        elif agl_m >= WAVE_ALTITUDE_FULL_STRENGTH_AGL_M:
            low_factor = 1.0
        else:
            low_factor = self._smoothstep(
                (agl_m - WAVE_ALTITUDE_MINIMUM_AGL_M)
                / (
                    WAVE_ALTITUDE_FULL_STRENGTH_AGL_M
                    - WAVE_ALTITUDE_MINIMUM_AGL_M
                )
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

        while (
            probes < WAVE_REGIONAL_PROBES_PER_TICK
            and self.regional_next < len(self.regional_keys)
        ):
            key = self.regional_keys[self.regional_next]
            self.regional_next += 1

            cell = self.regional_cells[key]

            if cell["attempted"]:
                continue

            cell["sample"] = terrain.sample_location(
                cell["latitude"],
                cell["longitude"],
                altitude_msl_m,
            )
            cell["attempted"] = True
            probes += 1
            self._record_probed_cell(key, cell)

        if self.regional_next >= len(self.regional_keys):
            self.regional_scan_complete = True
            return True

        return False

    # Terrain assessment -------------------------------------------------

    def _candidates(self, cells):
        if self.wind_to_bearing_degrees is None or self.regional_bounds is None:
            return []

        elevations = {
            key: cell["sample"]["elevation_msl_m"]
            for key, cell in cells.items()
            if self._dry(cell)
        }

        if len(elevations) < WAVE_MIN_CREST_POINTS:
            return []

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

        for (x_index, y_index), elevation in elevations.items():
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
                    continue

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

    def _wind_strength_factor(self):
        if self.wind_speed_mps <= WAVE_MIN_CROSSWIND_MPS:
            return WAVE_WIND_STRENGTH_FLOOR

        fraction = min(
            1.0,
            (self.wind_speed_mps - WAVE_MIN_CROSSWIND_MPS)
            / max(
                1.0,
                WAVE_STRONG_CROSSWIND_MPS - WAVE_MIN_CROSSWIND_MPS,
            ),
        )

        return (
            WAVE_WIND_STRENGTH_FLOOR
            + (1.0 - WAVE_WIND_STRENGTH_FLOOR) * fraction
        )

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
            else:
                self._miss_source(source, elapsed_seconds)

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
        source["terrain_strength"] = candidate["terrain_strength"]
        source["span_m"] = candidate["span_m"]
        source["mean_drop_m"] = candidate["mean_drop_m"]
        source["score"] = candidate["score"]
        source["half_length_m"] = candidate["half_length_m"]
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
                self._begin_fade(source, revivable=False)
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
        source["terrain_strength"] = candidate["terrain_strength"]
        source["span_m"] = candidate["span_m"]
        source["mean_drop_m"] = candidate["mean_drop_m"]
        source["score"] = candidate["score"]
        source["half_length_m"] = candidate["half_length_m"]
        source["crest_elevation_msl_m"] = candidate[
            "crest_elevation_msl_m"
        ]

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

        if (
            source["state"] == "candidate"
            or source["relocation_seconds"]
            >= WAVE_SOURCE_RELOCATION_CONFIRM_SECONDS
        ):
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
        """
        nearest = None
        nearest_cross_m = float("inf")

        for candidate in candidates:
            if id(candidate) in matched:
                continue

            if (
                self._axis_difference(
                    source["bearing_degrees"],
                    candidate["bearing_degrees"],
                )
                > WAVE_SOURCE_FOOTPRINT_AXIS_DIFFERENCE_DEGREES
            ):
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

            if (
                cross_m < WAVE_SOURCE_CROSS_CREST_MATCH_M
                and along_m < WAVE_SOURCE_ALONG_CREST_MATCH_M
                and cross_m < nearest_cross_m
            ):
                nearest = candidate
                nearest_cross_m = cross_m

        return nearest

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

    def _assess_environment(self, weather):
        if not weather.available:
            self._close_environment("weather unavailable")
            return

        if weather.precipitation_rate_alt > WAVE_MAX_PRECIPITATION_RATE:
            self._close_environment(
                f"precipitation {weather.precipitation_rate_alt:.2f}; "
                "wave gate closed"
            )
            return

        if weather.precipitation_on_aircraft_ratio > 0.0:
            self._close_environment(
                "precipitation on aircraft; wave gate closed"
            )
            return

        if any(
            cloud["type"] == "Cumulonimbus"
            and cloud["coverage_percent"] > 0.0
            for cloud in weather.cloud_layers
        ):
            self._close_environment(
                "cumulonimbus present; wave gate closed"
            )
            return

        if weather.thermal_climb_mps > WAVE_MAX_CONVECTIVE_CLIMB_MPS:
            self._close_environment(
                f"convective climb {weather.thermal_climb_mps:.1f} m/s; "
                "wave gate closed"
            )
            return

        history = weather.wave_wind_history
        if len(history) < 2:
            self._close_steadiness_gate("collecting wind history")
            return

        history_seconds = (
            history[-1]["age_seconds"]
            - history[0]["age_seconds"]
        )
        if history_seconds < WAVE_WIND_MIN_HISTORY_SECONDS:
            self._close_steadiness_gate(
                f"wind history {history_seconds:.0f}/"
                f"{WAVE_WIND_MIN_HISTORY_SECONDS:.0f} s"
            )
            return

        speeds = [sample["wind_speed_mps"] for sample in history]
        speed_range = max(speeds) - min(speeds)
        if speed_range > WAVE_WIND_MAX_SPEED_RANGE_MPS:
            self._close_steadiness_gate(
                f"wind speed spread {speed_range:.1f} m/s; "
                f"limit {WAVE_WIND_MAX_SPEED_RANGE_MPS:.1f} m/s"
            )
            return

        direction_spread = self._direction_spread_degrees(
            [
                sample["wind_direction_degrees"]
                for sample in history
            ]
        )
        if direction_spread > WAVE_WIND_MAX_DIRECTION_SPREAD_DEGREES:
            self._close_steadiness_gate(
                f"wind direction spread {direction_spread:.0f} deg; "
                f"limit {WAVE_WIND_MAX_DIRECTION_SPREAD_DEGREES:.0f} deg"
            )
            return

        self.environment_eligible = True
        self.environment_message = (
            f"steady wind {history_seconds:.0f} s; "
            f"speed spread {speed_range:.1f} m/s; "
            f"direction spread {direction_spread:.0f} deg"
        )

    def _close_environment(self, message):
        self.environment_eligible = False
        self.environment_message = message

    def _close_steadiness_gate(self, message):
        if self.reposition_grace_seconds > 0.0 and self.environment_eligible:
            self.environment_message = (
                f"{message}; held open after reposition for "
                f"{self.reposition_grace_seconds:.0f} s"
            )
            return

        self._close_environment(message)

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

        crosswind_angle = self._axis_difference(
            self.wind_to_bearing_degrees,
            source["bearing_degrees"],
        )
        source["crosswind_angle_degrees"] = crosswind_angle

        if self.wind_speed_mps < WAVE_MIN_CROSSWIND_MPS:
            source["wind_eligible"] = False
            source["eligibility_message"] = (
                f"wind {self.wind_speed_mps:.1f} m/s; needs "
                f"{WAVE_MIN_CROSSWIND_MPS:.1f} m/s"
            )
            return

        if crosswind_angle < WAVE_MIN_CROSSWIND_ANGLE_DEGREES:
            source["wind_eligible"] = False
            source["eligibility_message"] = (
                f"crosswind {crosswind_angle:.0f} deg; needs "
                f"{WAVE_MIN_CROSSWIND_ANGLE_DEGREES:.0f} deg"
            )
            return

        strength = max(
            0.05,
            min(
                1.0,
                source["terrain_strength"]
                * self._wind_strength_factor()
                * math.sin(math.radians(crosswind_angle)),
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
                if (
                    source["ineligible_seconds"]
                    < WAVE_SOURCE_INELIGIBLE_GRACE_SECONDS
                ):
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

    def _build_geometry(self):
        self.wave_bands = []
        self.rotor_zones = []
        self.rotor_zone = None
        self.blocked_source_count = 0
        self.band_spacing_m = self._band_spacing()

        if not self.blocking_sorted:
            self.blocking_cells.sort(reverse=True)
            self.blocking_sorted = True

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
                "blockers": self._blockers_above(
                    source.get("crest_elevation_msl_m")
                ),
            }

            if not self._append_geometry(source_geometry):
                self.blocked_source_count += 1

            self._append_rotor_zone(source_geometry)

        for zone in self.wave_bands:
            self._set_relative_center(zone)

        for zone in self.rotor_zones:
            self._set_relative_center(zone)

        self.display_strength = max(
            (band["strength"] for band in self.wave_bands),
            default=0.0,
        )

        self.rotor_zone = (
            max(self.rotor_zones, key=lambda zone: zone["strength"])
            if self.rotor_zones
            else None
        )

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

    def _append_geometry(self, geometry):
        wind_east, wind_north = self._vector(
            self.wind_to_bearing_degrees,
            1.0,
        )
        emitted = 0
        spacing = self.band_spacing_m
        half_width_m = spacing * WAVE_BAND_HALF_WIDTH_FRACTION

        for index in range(WAVE_BAND_COUNT):
            distance_m = spacing * (index + 1)

            center_east_m = geometry["east_m"] + wind_east * distance_m
            center_north_m = geometry["north_m"] + wind_north * distance_m
            bearing_degrees = geometry["bearing_degrees"]

            if self._footprint_blocked_by_terrain(
                center_east_m,
                center_north_m,
                bearing_degrees,
                geometry["half_length_m"],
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
                    "strength": (
                        geometry["strength"]
                        * (
                            WAVE_PRIMARY_DECAY_FACTOR
                            ** (index // 2)
                        )
                    ),
                    "center_east_m": center_east_m,
                    "center_north_m": center_north_m,
                    "bearing_degrees": bearing_degrees,
                    "half_length_m": geometry["half_length_m"],
                    "half_width_m": half_width_m,
                }
            )
            emitted += 1

        return emitted > 0

    def _append_rotor_zone(self, geometry):
        wind_east, wind_north = self._vector(
            self.wind_to_bearing_degrees,
            1.0,
        )

        center_distance_m = (
            WAVE_ROTOR_START_DISTANCE_M + WAVE_ROTOR_END_DISTANCE_M
        ) / 2.0

        center_east_m = geometry["east_m"] + wind_east * center_distance_m
        center_north_m = geometry["north_m"] + wind_north * center_distance_m
        bearing_degrees = geometry["bearing_degrees"]

        if self._footprint_blocked_by_terrain(
            center_east_m,
            center_north_m,
            bearing_degrees,
            geometry["half_length_m"],
            WAVE_ROTOR_HALF_WIDTH_M,
            geometry["blockers"],
        ):
            return

        self._add_or_merge_rotor_zone(
            {
                "kind": "Rotor sink",
                "strength": geometry["strength"],
                "center_east_m": center_east_m,
                "center_north_m": center_north_m,
                "bearing_degrees": bearing_degrees,
                "half_length_m": geometry["half_length_m"],
                "half_width_m": WAVE_ROTOR_HALF_WIDTH_M,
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

    def _footprint_blocked_by_terrain(
        self,
        center_east_m,
        center_north_m,
        bearing_degrees,
        half_length_m,
        half_width_m,
        blockers,
    ):
        if not blockers:
            return False

        along_east, along_north = self._vector(bearing_degrees, 1.0)
        cross_east, cross_north = self._vector(
            bearing_degrees + 90.0,
            1.0,
        )

        for _, east, north in blockers:
            relative_east = east - center_east_m
            relative_north = north - center_north_m

            along = (
                relative_east * along_east
                + relative_north * along_north
            )
            cross = (
                relative_east * cross_east
                + relative_north * cross_north
            )

            if abs(along) <= half_length_m and abs(cross) <= half_width_m:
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

            if view["valid"]:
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

        view["attempted"] = True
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
            self.wind_to_bearing_degrees = None
            self.wind_speed_mps = 0.0
            self.wind_sample_label = "Unavailable"
            return

        sample = next(
            (
                item
                for item in weather.vertical_wind_samples
                if item["label"] == "Ridge proxy"
            ),
            None,
        )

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