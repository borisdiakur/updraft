"""OBJ-instancing renderer for diagnostic lenticular clouds."""

import math
import random
from pathlib import Path

from XPPython3 import xp

from .constants import (
    AIRCRAFT_UPDATE_INTERVAL_SECONDS,
    LENTICULAR_CLOUD_NAMES,
    LENTICULAR_DEFAULT_HEIGHT_ABOVE_CREST_M,
    LENTICULAR_FULL_ALTITUDE_MIN_SOURCE_STRENGTH,
    LENTICULAR_INSPECTION_ALTITUDE_STEP_M,
    LENTICULAR_INSPECTION_BASE_OFFSET_M,
    LENTICULAR_INSPECTION_SECONDARY_STACK_EAST_M,
    LENTICULAR_LAYER_MIN_HEIGHT_ABOVE_CREST_M,
    LENTICULAR_FALLBACK_SUNK_BELOW_CREST_M,
    LENTICULAR_REMOVE_MIN_SOURCE_STRENGTH,
    LENTICULAR_SUNK_BELOW_TERRAIN_M,
    WAVE_ALTITUDE_TOP_FADE_START_MSL_M,
    WAVE_BAND_FADE_ESTABLISHED_SECONDS,
    WAVE_BAND_FADE_SECONDS,
)

OBJECT_DIRECTORY = "Resources/plugins/PythonPlugins/updraft/clouds/"
CLOUDS_DIRECTORY = Path(__file__).resolve().parent / "clouds"
FALLBACK_SHAPE = "particle"


def asset_stem(shape, cloud_index):
    """File stem of a shape's main cloud (1) or its dim companion (2)."""
    return shape if cloud_index == 1 else f"{shape}_second"


def _cloud_filenames(clouds_dir, secondary):
    if not clouds_dir.is_dir():
        return []
    return sorted(
        path.name
        for path in clouds_dir.iterdir()
        if (
            path.is_file()
            and path.suffix.lower() == ".obj"
            and ("_second" in path.name) is secondary
        )
    )


def primary_cloud_filenames(clouds_dir=CLOUDS_DIRECTORY):
    """Return sorted primary cloud OBJ filenames excluding *_second*."""
    return _cloud_filenames(clouds_dir, secondary=False)


def secondary_cloud_filenames(clouds_dir=CLOUDS_DIRECTORY):
    """Return sorted secondary cloud OBJ filenames containing *_second*."""
    return _cloud_filenames(clouds_dir, secondary=True)


class LenticularCloudRenderer:
    """Shows two clouds per wave: a main one and a small, dim one.

    Each wave source gets its own pair, picked at random from
    LENTICULAR_CLOUD_NAMES: two different shapes, the first as a main
    cloud and the second as its dim companion. The pick is made when the
    source first gets its clouds and kept until they are removed.
    """

    def __init__(self, rng=None, clouds_dir=CLOUDS_DIRECTORY):
        self.rng = rng if rng is not None else random.Random()
        self.clouds_dir = Path(clouds_dir)
        self.object_refs = {}
        self.failed_assets = set()
        self.source_shapes = {}
        self.instances = {}
        # Instances sinking out after their source stopped being
        # eligible (blocked, unsuitable level, source gone): they
        # fade by descending over their entry's duration instead of
        # popping out, and revive if the source becomes eligible again.
        self.fading_instances = {}
        self._instance_sources = {}
        self._instance_altitudes = {}
        self.stack_instances = {}
        self.stack_origin = None
        self.stack_layout = []
        self.secondary_stack_layout = []
        self.message = "Lenticular cloud renderer not loaded."

    def update(
        self,
        wave_map,
        weather,
        settings,
        aircraft_state=None,
        render_cloud_stack=False,
    ):
        if render_cloud_stack:
            self._clear_wave_instances()
            self._update_cloud_stack(aircraft_state)
            return

        self._clear_stack_instances()

        if not settings.lenticular_clouds_enabled:
            self._clear_wave_instances()
            self.message = "Lenticular clouds disabled."
            return

        eligible_sources = self._eligible_sources(wave_map)
        active_keys = set()
        # Follow the smoothed geometry wind the bands are laid out
        # along, so clouds glide with the wave instead of teleporting
        # on raw wind-sample jumps (WaveMap stubs fall back to raw).
        wind_to_bearing_degrees = wave_map.wind_to_bearing_degrees
        geometry_bearing = getattr(
            wave_map, "_geometry_wind_bearing", None
        )

        if callable(geometry_bearing):
            smoothed_bearing = geometry_bearing()

            if smoothed_bearing is not None:
                wind_to_bearing_degrees = smoothed_bearing

        first_distance_m, second_distance_m = (
            wave_map.lenticular_distances()
        )
        # One cloud level for every source this update (the highest
        # suitable layer), so simultaneous waves never show clouds at
        # a scatter of per-source altitudes.
        cloud_level_msl_m = self._cloud_level(weather, eligible_sources)

        self._advance_fading_instances()

        for source in eligible_sources:
            source_id = source["source_id"]
            crest_elevation_msl_m = source.get("crest_elevation_msl_m")

            if crest_elevation_msl_m is None:
                continue

            if self._rendered_altitude(source, cloud_level_msl_m) is None:
                continue

            source_wind_bearing = wind_to_bearing_degrees
            if source_wind_bearing is None:
                source_wind_bearing = source.get(
                    "last_render_wind_to_bearing_degrees"
                )

            if source_wind_bearing is None:
                continue

            source["last_render_wind_to_bearing_degrees"] = (
                source_wind_bearing
            )

            for cloud_index, distance_m in (
                (1, first_distance_m),
                (2, second_distance_m),
            ):
                # A cloud at or beyond the terrain/crest that breaks
                # this train must not be shown, even though the source
                # itself is still eligible. WaveMap records that cutoff
                # in wind-direction metres from the crest.
                if distance_m >= source.get(
                    "blocked_downwind_m", float("inf")
                ):
                    continue

                # Fade endpoint is under this cloud's own terrain, so
                # the cloud sinks out of sight there instead of at a
                # crest-relative depth that lee valleys undercut.
                cloud_altitude_msl_m = self._rendered_altitude(
                    source,
                    cloud_level_msl_m,
                    self._sunk_altitude_msl(
                        wave_map, source, source_wind_bearing, distance_m
                    ),
                )

                if cloud_altitude_msl_m is None:
                    continue

                key = (source_id, cloud_index)
                instance = self.instances.get(key)

                if instance is None and key in self.fading_instances:
                    # The source is eligible again: cancel its fade-out.
                    instance = self.fading_instances.pop(key)["instance"]
                    self.instances[key] = instance

                if instance is None:
                    instance = self._create_instance(
                        source_id,
                        cloud_index,
                    )
                    if instance is None:
                        continue

                    self.instances[key] = instance

                active_keys.add(key)
                self._instance_sources[key] = dict(source)
                self._instance_altitudes[key] = cloud_altitude_msl_m

                # Reposition every frame. WaveMap deliberately smooths
                # source movement, and existing cloud instances need to
                # follow its stable pose rather than remain frozen at the
                # position where they were created.
                self._position_cloud(
                    instance,
                    source,
                    source_wind_bearing,
                    distance_m,
                    cloud_altitude_msl_m,
                )

        # Do not clear merely because no source is currently eligible.
        # Existing instances survive transient weather/wind/scan changes
        # and are only destroyed after their source has actually faded out.
        for key in list(self.instances.keys()):
            if key in active_keys:
                continue

            source_id, cloud_index = key
            source = self._source_by_id(
                wave_map.regional_sources,
                source_id,
            )
            cloud_distances_m = {
                1: first_distance_m,
                2: second_distance_m,
            }

            rendered_altitude_msl_m = (
                self._rendered_altitude(source, cloud_level_msl_m)
                if source is not None
                else None
            )

            if (
                source is not None
                and rendered_altitude_msl_m is not None
                and source.get("render_strength", 0.0)
                > LENTICULAR_REMOVE_MIN_SOURCE_STRENGTH
                and cloud_distances_m.get(
                    cloud_index, float("inf")
                )
                < source.get("blocked_downwind_m", float("inf"))
            ):
                # Keep fading with the wave instead of freezing at
                # full presence until an instant removal.
                bearing = source.get(
                    "last_render_wind_to_bearing_degrees",
                    wind_to_bearing_degrees,
                )

                if bearing is not None and cloud_index in cloud_distances_m:
                    distance_m = cloud_distances_m[cloud_index]
                    sunk_altitude_msl_m = self._rendered_altitude(
                        source,
                        cloud_level_msl_m,
                        self._sunk_altitude_msl(
                            wave_map, source, bearing, distance_m
                        ),
                    )
                    self._position_cloud(
                        self.instances[key],
                        source,
                        bearing,
                        distance_m,
                        sunk_altitude_msl_m,
                    )
                    self._instance_sources[key] = dict(source)
                    self._instance_altitudes[key] = sunk_altitude_msl_m

                continue

            # Not retained: sink out over the fade duration instead of
            # popping (unless already sunk deep by render decay, or
            # no snapshot exists to fade from).
            fade_source = (
                source
                if source is not None
                else self._instance_sources.get(key)
            )
            fade_bearing = (
                fade_source.get(
                    "last_render_wind_to_bearing_degrees",
                    wind_to_bearing_degrees,
                )
                if fade_source is not None
                else wind_to_bearing_degrees
            )
            fade_distance_m = cloud_distances_m.get(cloud_index)
            fade_to_altitude_msl_m = (
                self._sunk_altitude_msl(
                    wave_map, fade_source, fade_bearing, fade_distance_m
                )
                if fade_source is not None and fade_distance_m is not None
                else None
            )

            if self._begin_fade_out(
                key,
                source,
                rendered_altitude_msl_m,
                fade_distance_m,
                wind_to_bearing_degrees,
                fade_to_altitude_msl_m,
            ):
                continue

            xp.destroyInstance(self.instances[key])
            del self.instances[key]
            self._instance_sources.pop(key, None)
            self._instance_altitudes.pop(key, None)
            self._forget_source_if_gone(source_id)

        visible_count = len(self.instances) + len(self.fading_instances)

        if visible_count:
            self.message = (
                f"Lenticular clouds active: {visible_count} clouds "
                f"across {len(eligible_sources)} visual wave sources."
            )
        else:
            self.message = (
                "Lenticular clouds waiting for a confirmed wave source."
            )

    def clear(self):
        self._clear_wave_instances()
        self._clear_stack_instances()

    def _clear_wave_instances(self):
        for instance in self.instances.values():
            xp.destroyInstance(instance)

        for entry in self.fading_instances.values():
            xp.destroyInstance(entry["instance"])

        self.instances.clear()
        self.fading_instances.clear()
        self._instance_sources.clear()
        self._instance_altitudes.clear()
        self.source_shapes.clear()

    def _forget_source_if_gone(self, source_id):
        if not any(
            existing_id == source_id
            for existing_id, _ in self.instances
        ) and not any(
            existing_id == source_id
            for existing_id, _ in self.fading_instances
        ):
            self.source_shapes.pop(source_id, None)

    def _begin_fade_out(
        self,
        key,
        source,
        rendered_altitude_msl_m,
        distance_m,
        fallback_bearing,
        to_altitude_msl_m=None,
    ):
        """Move an instance into sinking fade-out; False = destroy now.

        Already-sunk instances (render decayed to the removal
        threshold, altitude deep under the local terrain) are
        destroyed at once — invisible already, so no pop. Everything
        else (newly blocked, unsuitable level, source gone) sinks
        over a strength-scaled duration from its current altitude to
        below the terrain under the cloud, so even a distant cloud
        dissolves instead of vanishing against low lee terrain.
        """
        snapshot = (
            dict(source)
            if source is not None
            else self._instance_sources.get(key)
        )

        if snapshot is None or distance_m is None:
            return False

        render_strength = float(snapshot.get("render_strength", 0.0))

        if (
            source is not None
            and rendered_altitude_msl_m is not None
            and render_strength <= LENTICULAR_REMOVE_MIN_SOURCE_STRENGTH
        ):
            return False

        crest_elevation_msl_m = snapshot.get("crest_elevation_msl_m")

        if crest_elevation_msl_m is None:
            return False

        bearing = snapshot.get(
            "last_render_wind_to_bearing_degrees", fallback_bearing
        )

        if bearing is None:
            bearing = fallback_bearing

        if bearing is None:
            return False

        from_altitude_msl_m = self._instance_altitudes.get(
            key, rendered_altitude_msl_m
        )

        if from_altitude_msl_m is None:
            from_altitude_msl_m = float(crest_elevation_msl_m)

        instance = self.instances.pop(key)
        self.fading_instances[key] = {
            "instance": instance,
            "source": snapshot,
            "bearing": bearing,
            "distance_m": distance_m,
            "age_seconds": 0.0,
            "duration_seconds": (
                WAVE_BAND_FADE_SECONDS
                + WAVE_BAND_FADE_ESTABLISHED_SECONDS
                * min(1.0, render_strength)
            ),
            "from_altitude_msl_m": float(from_altitude_msl_m),
            "to_altitude_msl_m": (
                float(to_altitude_msl_m)
                if to_altitude_msl_m is not None
                else float(crest_elevation_msl_m)
                - LENTICULAR_FALLBACK_SUNK_BELOW_CREST_M
            ),
        }
        return True

    def _advance_fading_instances(self):
        for key, entry in list(self.fading_instances.items()):
            entry["age_seconds"] += AIRCRAFT_UPDATE_INTERVAL_SECONDS
            fraction = (
                entry["age_seconds"] / entry["duration_seconds"]
            )

            if fraction >= 1.0:
                xp.destroyInstance(entry["instance"])
                del self.fading_instances[key]
                self._instance_sources.pop(key, None)
                self._instance_altitudes.pop(key, None)
                self._forget_source_if_gone(key[0])
                continue

            altitude_msl_m = entry["from_altitude_msl_m"] + (
                entry["to_altitude_msl_m"]
                - entry["from_altitude_msl_m"]
            ) * fraction
            self._position_cloud(
                entry["instance"],
                entry["source"],
                entry["bearing"],
                entry["distance_m"],
                altitude_msl_m,
            )
            self._instance_altitudes[key] = altitude_msl_m

    def _clear_stack_instances(self):
        for instance in self.stack_instances.values():
            xp.destroyInstance(instance)

        self.stack_instances.clear()
        self.stack_origin = None
        self.stack_layout = []
        self.secondary_stack_layout = []

    def _update_cloud_stack(self, aircraft_state):
        if aircraft_state is None or not getattr(
            aircraft_state,
            "datarefs_ok",
            True,
        ):
            self.message = (
                "Cloud inspection stack waiting for aircraft position."
            )
            return

        if self.stack_origin is None:
            self.stack_origin = (
                float(aircraft_state.latitude),
                float(aircraft_state.longitude),
                float(aircraft_state.altitude_msl_m)
                + LENTICULAR_INSPECTION_BASE_OFFSET_M,
            )

        latitude, longitude, base_altitude_msl_m = self.stack_origin
        primary_filenames = primary_cloud_filenames(self.clouds_dir)
        secondary_filenames = secondary_cloud_filenames(self.clouds_dir)
        active_filenames = set(primary_filenames) | set(secondary_filenames)

        for filename in list(self.stack_instances.keys()):
            if filename not in active_filenames:
                xp.destroyInstance(self.stack_instances[filename])
                del self.stack_instances[filename]

        self.stack_layout = self._place_stack_column(
            primary_filenames,
            latitude,
            longitude,
            base_altitude_msl_m,
        )
        secondary_lat, secondary_lon = self._offset_location(
            latitude,
            longitude,
            LENTICULAR_INSPECTION_SECONDARY_STACK_EAST_M,
            0.0,
        )
        self.secondary_stack_layout = self._place_stack_column(
            secondary_filenames,
            secondary_lat,
            secondary_lon,
            base_altitude_msl_m,
        )

        if self.stack_instances:
            self.message = (
                f"Cloud inspection stack active: {len(self.stack_layout)} "
                f"primary + {len(self.secondary_stack_layout)} secondary variants."
            )
        else:
            self.message = (
                "Cloud inspection stack: no cloud OBJs loaded."
            )

    def _place_stack_column(
        self,
        filenames,
        latitude,
        longitude,
        base_altitude_msl_m,
    ):
        layout = []
        for index, filename in enumerate(filenames):
            altitude_msl_m = (
                base_altitude_msl_m
                + index * LENTICULAR_INSPECTION_ALTITUDE_STEP_M
            )
            instance = self.stack_instances.get(filename)
            if instance is None:
                object_ref = self._object_ref_for_filename(filename)
                if object_ref is None:
                    continue
                instance = xp.createInstance(object_ref)
                self.stack_instances[filename] = instance

            local_x, local_y, local_z = xp.worldToLocal(
                latitude,
                longitude,
                altitude_msl_m,
            )
            xp.instanceSetPosition(
                instance,
                (local_x, local_y, local_z, 0.0, 0.0, 0.0),
            )
            layout.append((filename, altitude_msl_m))
        return layout

    def _shapes_for(self, source_id):
        """The source's two shapes, picked on first use.

        The second cloud never has the same shape as the first, and
        no shape repeats across simultaneously live sources either:
        two identical pairs at different ridges read as duplicates
        of one cloud, not as two waves' clouds.
        """
        shapes = self.source_shapes.get(source_id)

        if shapes is None:
            used = set()

            for other_id, pair in self.source_shapes.items():
                if other_id == source_id:
                    continue

                if any(
                    existing_id == other_id
                    for existing_id, _index in self.instances
                ):
                    used.update(pair)

            pool = [
                name
                for name in LENTICULAR_CLOUD_NAMES
                if name not in used
            ]

            if len(pool) < 2:
                pool = list(LENTICULAR_CLOUD_NAMES)

            first = self.rng.choice(pool)
            second = self.rng.choice(
                [name for name in pool if name != first]
            )
            shapes = (first, second)
            self.source_shapes[source_id] = shapes

        return shapes

    def _create_instance(self, source_id, cloud_index):
        shape = self._shapes_for(source_id)[cloud_index - 1]
        object_ref = self._object_ref(asset_stem(shape, cloud_index))

        if object_ref is None:
            object_ref = self._object_ref(
                asset_stem(FALLBACK_SHAPE, cloud_index)
            )

        if object_ref is None:
            return None

        return xp.createInstance(object_ref)

    def _object_ref(self, stem):
        """Load an OBJ once by shape stem; failed loads are not retried."""
        return self._object_ref_for_filename(f"lenticular_{stem}.obj")

    def _object_ref_for_filename(self, filename):
        """Load an OBJ once by filename; failed loads are not retried."""
        if filename in self.object_refs:
            return self.object_refs[filename]

        if filename in self.failed_assets:
            return None

        path = f"{OBJECT_DIRECTORY}{filename}"
        object_ref = xp.loadObject(path)

        if object_ref is None:
            self.failed_assets.add(filename)
            self.message = f"Lenticular OBJ load failed: {path}"
            print(f"[Updraft] {self.message}")
            return None

        self.object_refs[filename] = object_ref
        return object_ref

    def _eligible_sources(self, wave_map):
        """Return sources whose persistent visual envelope is non-zero.

        This deliberately follows WaveMap's render_strength instead of
        raw wind_eligible/strength. The latter are instantaneous diagnostic
        results and can flicker while WaveMap retains the visual system.
        """
        return [
            source
            for source in wave_map.regional_sources
            if (
                source.get("state") in ("active", "fading")
                and source.get("render_strength", 0.0)
                > LENTICULAR_REMOVE_MIN_SOURCE_STRENGTH
                and source.get("crest_elevation_msl_m") is not None
            )
        ]

    def _cloud_level(self, weather, sources):
        """The single cloud level for every source this update.

        Lenticulars form in the moist layer, not at a fixed height
        above the ridge. The highest suitable layer (by midpoint,
        cumulonimbus excluded) is the one level for all clouds, so
        simultaneous waves never show at a scatter of per-source
        altitudes; a source whose crest reaches within the minimum
        height of that level gets no cloud rather than a lower one
        (see `_rendered_altitude`). Without a suitable layer, one
        shared default above the highest eligible crest.
        """
        layers = []

        if weather is not None and weather.available:
            for layer in weather.cloud_layers:
                if layer["type"] == "Cumulonimbus":
                    continue

                middle = (layer["base_msl_m"] + layer["top_msl_m"]) / 2.0

                if middle <= WAVE_ALTITUDE_TOP_FADE_START_MSL_M:
                    layers.append(middle)

        if layers:
            return max(layers)

        crests = [
            float(source["crest_elevation_msl_m"])
            for source in sources
            if source.get("crest_elevation_msl_m") is not None
        ]

        if not crests:
            return None

        return max(crests) + LENTICULAR_DEFAULT_HEIGHT_ABOVE_CREST_M

    def _sunk_altitude_msl(self, wave_map, source, bearing_degrees, distance_m):
        """Endpoint of the cloud fade: below the terrain under the cloud.

        The cloud fades with its wave by sinking from the cloud level
        to under the local ground, so whichever way the wave's render
        fade goes — wherever the cloud sits, in a valley or on a
        plateau — it is occluded by terrain at the end instead of
        popping out while still above low lee ground. Falls back to
        deep under the crest when no sampled terrain is near.
        """
        crest_elevation_msl_m = source.get("crest_elevation_msl_m")
        fallback_msl_m = (
            float(crest_elevation_msl_m)
            - LENTICULAR_FALLBACK_SUNK_BELOW_CREST_M
            if crest_elevation_msl_m is not None
            else None
        )
        east_m = source.get("east_m")
        north_m = source.get("north_m")

        if (
            east_m is None
            or north_m is None
            or bearing_degrees is None
        ):
            return fallback_msl_m

        bearing_radians = math.radians(bearing_degrees)
        cloud_east_m = east_m + distance_m * math.sin(bearing_radians)
        cloud_north_m = north_m + distance_m * math.cos(bearing_radians)
        terrain_msl_m = self._terrain_near_msl(
            wave_map, cloud_east_m, cloud_north_m
        )

        if terrain_msl_m is None:
            return fallback_msl_m

        return terrain_msl_m - LENTICULAR_SUNK_BELOW_TERRAIN_M

    @staticmethod
    def _terrain_near_msl(wave_map, east_m, north_m):
        """Sampled terrain elevation nearest a point, or None if far.

        Uses WaveMap's sampled regional cells (500 m grid, retained
        well beyond the scan window); nearest within 3 km counts.
        """
        cells = getattr(wave_map, "regional_cells", None) or {}
        best_msl_m = None
        best_distance_sq_m = 3000.0 * 3000.0

        for cell in cells.values():
            if not isinstance(cell, dict):
                continue

            sample = cell.get("sample")
            cell_east_m = cell.get("east_m")
            cell_north_m = cell.get("north_m")

            if sample is None or cell_east_m is None or cell_north_m is None:
                continue

            distance_sq_m = (cell_east_m - east_m) ** 2 + (
                cell_north_m - north_m
            ) ** 2

            if distance_sq_m < best_distance_sq_m:
                elevation_msl_m = sample.get("elevation_msl_m")

                if elevation_msl_m is not None:
                    best_distance_sq_m = distance_sq_m
                    best_msl_m = float(elevation_msl_m)

        return best_msl_m

    def _rendered_altitude(self, source, cloud_level_msl_m, sunk_msl_m=None):
        """Altitude for a source's clouds at its current render strength.

        Clouds fade with their wave by sinking from the shared cloud
        level toward the sunk endpoint (under the local terrain, see
        `_sunk_altitude_msl`) as render strength falls, so a dying
        wave's clouds descend and vanish with it instead of staying
        at full presence and then popping out. Returns None when the
        shared level is unusable for this crest (too low above it,
        or no level at all).
        """
        if cloud_level_msl_m is None:
            return None

        crest_elevation_msl_m = source.get("crest_elevation_msl_m")

        if crest_elevation_msl_m is None:
            return None

        crest_elevation_msl_m = float(crest_elevation_msl_m)

        if cloud_level_msl_m < (
            crest_elevation_msl_m
            + LENTICULAR_LAYER_MIN_HEIGHT_ABOVE_CREST_M
        ):
            return None

        if sunk_msl_m is None:
            sunk_msl_m = (
                crest_elevation_msl_m
                - LENTICULAR_FALLBACK_SUNK_BELOW_CREST_M
            )
        factor = min(
            1.0,
            max(
                0.0,
                source.get("render_strength", 0.0)
                / LENTICULAR_FULL_ALTITUDE_MIN_SOURCE_STRENGTH,
            ),
        )

        return sunk_msl_m + (cloud_level_msl_m - sunk_msl_m) * factor

    def _source_by_id(self, sources, source_id):
        return next(
            (
                source
                for source in sources
                if source.get("source_id") == source_id
            ),
            None,
        )

    def _position_cloud(
        self,
        instance,
        source,
        wind_to_bearing_degrees,
        distance_m,
        altitude_msl_m,
    ):
        east_m, north_m = self._vector(
            wind_to_bearing_degrees,
            distance_m,
        )
        latitude, longitude = self._offset_location(
            source["latitude"],
            source["longitude"],
            east_m,
            north_m,
        )

        local_x, local_y, local_z = xp.worldToLocal(
            latitude,
            longitude,
            altitude_msl_m,
        )

        cloud_heading_degrees = (
            source["bearing_degrees"] % 360.0
        )

        xp.instanceSetPosition(
            instance,
            (
                local_x,
                local_y,
                local_z,
                0.0,
                cloud_heading_degrees,
                0.0,
            ),
        )

    def _vector(self, bearing_degrees, distance_m):
        bearing_radians = math.radians(bearing_degrees)
        return (
            distance_m * math.sin(bearing_radians),
            distance_m * math.cos(bearing_radians),
        )

    def _offset_location(
        self,
        latitude,
        longitude,
        east_m,
        north_m,
    ):
        earth_radius_m = 6371000.0
        offset_latitude = latitude + math.degrees(
            north_m / earth_radius_m
        )
        offset_longitude = longitude + math.degrees(
            east_m
            / (
                earth_radius_m
                * math.cos(math.radians(latitude))
            )
        )
        return offset_latitude, offset_longitude