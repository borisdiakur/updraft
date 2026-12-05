"""OBJ-instancing renderer for diagnostic lenticular clouds."""

import math

from XPPython3 import xp

from .constants import (
    LENTICULAR_CREATE_MIN_SOURCE_STRENGTH,
    LENTICULAR_DEFAULT_HEIGHT_ABOVE_CREST_M,
    LENTICULAR_LAYER_MIN_HEIGHT_ABOVE_CREST_M,
    LENTICULAR_REMOVE_MIN_SOURCE_STRENGTH,
    WAVE_ALTITUDE_TOP_FADE_START_MSL_M,
)


class LenticularCloudRenderer:
    PRIMARY_OBJECT_PATH = (
        "Resources/plugins/PythonPlugins/updraft/"
        "lenticular_particle.obj"
    )
    SECONDARY_OBJECT_PATH = (
        "Resources/plugins/PythonPlugins/updraft/"
        "lenticular_particle_second.obj"
    )

    def __init__(self):
        self.primary_object_ref = None
        self.secondary_object_ref = None
        self.instances = {}
        self.load_attempted = False
        self.message = "Lenticular cloud renderer not loaded."

    def update(self, wave_map, weather, settings):
        if not settings.lenticular_clouds_enabled:
            self.clear()
            self.message = "Lenticular clouds disabled."
            return

        if not self._load_objects():
            return

        eligible_sources = self._eligible_sources(wave_map)
        active_keys = set()
        wind_to_bearing_degrees = wave_map.wind_to_bearing_degrees
        first_distance_m, second_distance_m = (
            wave_map.lenticular_distances()
        )

        for source in eligible_sources:
            source_id = source["source_id"]
            crest_elevation_msl_m = source.get("crest_elevation_msl_m")

            if crest_elevation_msl_m is None:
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

            cloud_altitude_msl_m = self._cloud_altitude(
                float(crest_elevation_msl_m),
                weather,
            )

            for cloud_index, distance_m, obj_ref in (
                (
                    1,
                    first_distance_m,
                    self.primary_object_ref,
                ),
                (
                    2,
                    second_distance_m,
                    self.secondary_object_ref,
                ),
            ):
                key = (source_id, cloud_index)
                instance = self.instances.get(key)

                if instance is None:
                    if (
                        source.get("render_strength", 0.0)
                        < LENTICULAR_CREATE_MIN_SOURCE_STRENGTH
                    ):
                        continue

                    instance = xp.createInstance(obj_ref)
                    if instance is None:
                        continue

                    self.instances[key] = instance

                active_keys.add(key)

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

            source_id, _ = key
            source = self._source_by_id(
                wave_map.regional_sources,
                source_id,
            )

            if (
                source is not None
                and source.get("render_strength", 0.0)
                > LENTICULAR_REMOVE_MIN_SOURCE_STRENGTH
            ):
                continue

            xp.destroyInstance(self.instances[key])
            del self.instances[key]

        if self.instances:
            self.message = (
                f"Lenticular clouds active: {len(self.instances)} clouds "
                f"across {len(eligible_sources)} visual wave sources."
            )
        else:
            self.message = (
                "Lenticular clouds waiting for a confirmed wave source."
            )

    def clear(self):
        for instance in self.instances.values():
            xp.destroyInstance(instance)

        self.instances.clear()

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

    def _cloud_altitude(self, crest_elevation_msl_m, weather):
        """Place the cloud in the lowest suitable weather cloud layer.

        Lenticulars form in the moist layer, not at a fixed height above
        the ridge. Without a suitable layer, use a default height.
        """
        minimum = (
            crest_elevation_msl_m
            + LENTICULAR_LAYER_MIN_HEIGHT_ABOVE_CREST_M
        )
        layers = []

        if weather is not None and weather.available:
            for layer in weather.cloud_layers:
                if layer["type"] == "Cumulonimbus":
                    continue

                middle = (layer["base_msl_m"] + layer["top_msl_m"]) / 2.0

                if minimum <= middle <= WAVE_ALTITUDE_TOP_FADE_START_MSL_M:
                    layers.append(middle)

        if layers:
            return min(layers)

        return (
            crest_elevation_msl_m
            + LENTICULAR_DEFAULT_HEIGHT_ABOVE_CREST_M
        )

    def _source_by_id(self, sources, source_id):
        return next(
            (
                source
                for source in sources
                if source.get("source_id") == source_id
            ),
            None,
        )

    def _load_objects(self):
        if (
            self.primary_object_ref is not None
            and self.secondary_object_ref is not None
        ):
            return True

        if self.load_attempted:
            return False

        self.load_attempted = True

        self.primary_object_ref = xp.loadObject(
            self.PRIMARY_OBJECT_PATH
        )
        if self.primary_object_ref is None:
            self.message = (
                "Primary lenticular OBJ load failed: "
                f"{self.PRIMARY_OBJECT_PATH}"
            )
            print(f"[Updraft] {self.message}")
            return False

        self.secondary_object_ref = xp.loadObject(
            self.SECONDARY_OBJECT_PATH
        )
        if self.secondary_object_ref is None:
            self.message = (
                "Second lenticular OBJ load failed: "
                f"{self.SECONDARY_OBJECT_PATH}"
            )
            print(f"[Updraft] {self.message}")
            return False

        self.message = "Lenticular cloud OBJ assets loaded."
        print(f"[Updraft] {self.message}")
        return True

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