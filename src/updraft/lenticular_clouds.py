"""OBJ-instancing renderer for diagnostic lenticular clouds."""

import math
import random

from XPPython3 import xp

from .constants import (
    LENTICULAR_CLOUD_NAMES,
    LENTICULAR_CREATE_MIN_SOURCE_STRENGTH,
    LENTICULAR_DEFAULT_HEIGHT_ABOVE_CREST_M,
    LENTICULAR_LAYER_MIN_HEIGHT_ABOVE_CREST_M,
    LENTICULAR_REMOVE_MIN_SOURCE_STRENGTH,
    WAVE_ALTITUDE_TOP_FADE_START_MSL_M,
)

OBJECT_DIRECTORY = "Resources/plugins/PythonPlugins/updraft/clouds/"
FALLBACK_SHAPE = "particle"


def asset_stem(shape, cloud_index):
    """File stem of a shape's main cloud (1) or its dim companion (2)."""
    return shape if cloud_index == 1 else f"{shape}_second"


class LenticularCloudRenderer:
    """Shows two clouds per wave: a main one and a small, dim one.

    Each wave source gets its own pair, picked at random from
    LENTICULAR_CLOUD_NAMES: two different shapes, the first as a main
    cloud and the second as its dim companion. The pick is made when the
    source first gets its clouds and kept until they are removed.
    """

    def __init__(self, rng=None):
        self.rng = rng if rng is not None else random.Random()
        self.object_refs = {}
        self.failed_assets = set()
        self.source_shapes = {}
        self.instances = {}
        self.message = "Lenticular cloud renderer not loaded."

    def update(self, wave_map, weather, settings):
        if not settings.lenticular_clouds_enabled:
            self.clear()
            self.message = "Lenticular clouds disabled."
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

            for cloud_index, distance_m in (
                (1, first_distance_m),
                (2, second_distance_m),
            ):
                key = (source_id, cloud_index)
                instance = self.instances.get(key)

                if instance is None:
                    if (
                        source.get("render_strength", 0.0)
                        < LENTICULAR_CREATE_MIN_SOURCE_STRENGTH
                    ):
                        continue

                    instance = self._create_instance(
                        source_id,
                        cloud_index,
                    )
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

            if not any(
                existing_id == source_id
                for existing_id, _ in self.instances
            ):
                self.source_shapes.pop(source_id, None)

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
        self.source_shapes.clear()

    def _shapes_for(self, source_id):
        """The source's two shapes, picked on first use.

        The second cloud never has the same shape as the first.
        """
        shapes = self.source_shapes.get(source_id)

        if shapes is None:
            first = self.rng.choice(LENTICULAR_CLOUD_NAMES)
            second = self.rng.choice(
                [
                    name
                    for name in LENTICULAR_CLOUD_NAMES
                    if name != first
                ]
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
        """Load an OBJ once; a file that fails to load is not retried."""
        if stem in self.object_refs:
            return self.object_refs[stem]

        if stem in self.failed_assets:
            return None

        path = f"{OBJECT_DIRECTORY}lenticular_{stem}.obj"
        object_ref = xp.loadObject(path)

        if object_ref is None:
            self.failed_assets.add(stem)
            self.message = f"Lenticular OBJ load failed: {path}"
            print(f"[Updraft] {self.message}")
            return None

        self.object_refs[stem] = object_ref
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

    def _cloud_altitude(self, crest_elevation_msl_m, weather):
        """Place the cloud in the highest suitable weather cloud layer.

        Lenticulars form in the moist layer, not at a fixed height above
        the ridge. Using the top layer keeps every wave's clouds at one
        height instead of splitting them over several cloud bases.
        Without a suitable layer, use a default height.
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
            return max(layers)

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