import math

from XPPython3 import xp

from .constants import (
    ENVIRONMENT_SAMPLE_INTERVAL_SECONDS,
    TERRAIN_GRID_HALF_SIZE,
    TERRAIN_GRID_RECENTER_DISTANCE_M,
    TERRAIN_GRID_SPACING_M,
)


class TerrainState:
    def __init__(self):
        self.probe = None

        self.paused_dataref = xp.findDataRef(
            "sim/time/paused"
        )

        self.available = False
        self.message = "Terrain probe not initialized."

        self.grid_targets = []
        self.samples_by_key = {}
        self.samples = []
        self.center_sample = None

        self.grid_center_latitude = None
        self.grid_center_longitude = None

        self.next_target_index = 0
        self.last_update_mode = "Not sampled"
        self.last_sample_key = None

        self.derived_agl_m = None
        self.slope_magnitude_degrees = None
        self.slope_aspect_degrees = None
        self.gradient_bearing_degrees = None
        self.ridge_line_bearing_degrees = None
        self.center_is_wet = None
        self.grid_is_all_water = False
        self.nearest_water_distance_m = None

        self.time_since_update = (
            ENVIRONMENT_SAMPLE_INTERVAL_SECONDS
        )

    def create_probe(self):
        if self.probe is not None:
            return

        self.probe = xp.createProbe(xp.ProbeY)

        if self.probe is None:
            self.available = False
            self.message = "Could not create terrain probe."
            print("[Updraft] Could not create terrain probe")
            return

        self.message = "Terrain probe initialized."
        print("[Updraft] Terrain probe initialized")

    def destroy_probe(self):
        if self.probe is None:
            return

        xp.destroyProbe(self.probe)
        self.probe = None

        self.available = False
        self.grid_targets = []
        self.samples_by_key = {}
        self.samples = []
        self.center_sample = None

        self.clear_derived_values()

        print("[Updraft] Terrain probe destroyed")

    def update_if_due(
        self,
        latitude,
        longitude,
        altitude_msl_m,
        elapsed_seconds,
    ):
        if self.simulation_is_paused():
            self.message = (
                "Terrain sampling paused; cached grid retained."
            )
            return

        self.time_since_update += max(0.0, elapsed_seconds)

        if (
            self.time_since_update
            < ENVIRONMENT_SAMPLE_INTERVAL_SECONDS
        ):
            return

        self.time_since_update = 0.0

        if self.probe is None:
            self.available = False
            self.message = "Terrain probe is not initialized."
            return

        if not self.position_is_valid(latitude, longitude):
            self.available = False
            self.message = "Waiting for valid aircraft position."
            self.samples = []
            self.center_sample = None
            self.clear_derived_values()
            return

        if self.grid_needs_rebuild(latitude, longitude):
            self.rebuild_grid(
                latitude=latitude,
                longitude=longitude,
                altitude_msl_m=altitude_msl_m,
            )

            self.refresh_all_targets(
                altitude_msl_m=altitude_msl_m
            )

            self.last_update_mode = "Full grid rebuild"

            self.update_cached_samples(
                aircraft_altitude_msl_m=altitude_msl_m
            )
            return

        self.refresh_next_target(
            altitude_msl_m=altitude_msl_m
        )

        self.last_update_mode = "Incremental refresh"

        self.update_cached_samples(
            aircraft_altitude_msl_m=altitude_msl_m
        )

    def simulation_is_paused(self):
        if self.paused_dataref is None:
            return False

        return bool(xp.getDatai(self.paused_dataref))

    def position_is_valid(self, latitude, longitude):
        return (
            -90.0 <= latitude <= 90.0
            and -180.0 <= longitude <= 180.0
        )

    def grid_needs_rebuild(self, latitude, longitude):
        if not self.grid_targets:
            return True

        if self.grid_center_latitude is None:
            return True

        if self.grid_center_longitude is None:
            return True

        distance_m = self.distance_between_locations_m(
            latitude_a=latitude,
            longitude_a=longitude,
            latitude_b=self.grid_center_latitude,
            longitude_b=self.grid_center_longitude,
        )

        return distance_m >= TERRAIN_GRID_RECENTER_DISTANCE_M

    def distance_between_locations_m(
        self,
        latitude_a,
        longitude_a,
        latitude_b,
        longitude_b,
    ):
        earth_radius_m = 6371000.0

        latitude_a_rad = math.radians(latitude_a)
        latitude_b_rad = math.radians(latitude_b)

        delta_latitude = latitude_b_rad - latitude_a_rad
        delta_longitude = math.radians(
            longitude_b - longitude_a
        )

        x = (
            delta_longitude
            * math.cos(
                (latitude_a_rad + latitude_b_rad) / 2.0
            )
        )

        y = delta_latitude

        return earth_radius_m * math.sqrt(
            (x * x) + (y * y)
        )

    def rebuild_grid(
        self,
        latitude,
        longitude,
        altitude_msl_m,
    ):
        self.grid_targets = []
        self.samples_by_key = {}
        self.samples = []
        self.center_sample = None
        self.next_target_index = 0
        self.last_sample_key = None

        self.clear_derived_values()

        self.grid_center_latitude = latitude
        self.grid_center_longitude = longitude

        try:
            local_x, local_y, local_z = xp.worldToLocal(
                latitude,
                longitude,
                altitude_msl_m,
            )
        except Exception as error:
            self.available = False
            self.message = (
                f"World-to-local conversion failed: {error}"
            )

            print(
                "[Updraft] World-to-local conversion failed: "
                f"{error}"
            )
            return

        for z_index in range(
            -TERRAIN_GRID_HALF_SIZE,
            TERRAIN_GRID_HALF_SIZE + 1,
        ):
            for x_index in range(
                -TERRAIN_GRID_HALF_SIZE,
                TERRAIN_GRID_HALF_SIZE + 1,
            ):
                target_x = (
                    local_x
                    + (x_index * TERRAIN_GRID_SPACING_M)
                )

                target_z = (
                    local_z
                    + (z_index * TERRAIN_GRID_SPACING_M)
                )

                try:
                    target_latitude, target_longitude, _ = (
                        xp.localToWorld(
                            target_x,
                            local_y,
                            target_z,
                        )
                    )
                except Exception as error:
                    print(
                        "[Updraft] Local-to-world conversion "
                        f"failed while rebuilding grid: {error}"
                    )
                    continue

                self.grid_targets.append(
                    {
                        "key": (x_index, z_index),
                        "x_index": x_index,
                        "z_index": z_index,
                        "latitude": target_latitude,
                        "longitude": target_longitude,
                    }
                )

        self.message = (
            f"Terrain grid rebuilt with "
            f"{len(self.grid_targets)} targets."
        )

    def refresh_all_targets(self, altitude_msl_m):
        for target in self.grid_targets:
            self.refresh_target(
                target=target,
                altitude_msl_m=altitude_msl_m,
            )

        self.next_target_index = 0

    def refresh_next_target(self, altitude_msl_m):
        if not self.grid_targets:
            self.available = False
            self.message = "Terrain grid has no targets."
            return

        target = self.grid_targets[self.next_target_index]

        self.refresh_target(
            target=target,
            altitude_msl_m=altitude_msl_m,
        )

        self.last_sample_key = target["key"]

        self.next_target_index = (
            self.next_target_index + 1
        ) % len(self.grid_targets)

    def refresh_target(self, target, altitude_msl_m):
        sample = self.probe_target(
            target=target,
            altitude_msl_m=altitude_msl_m,
        )

        if sample is None:
            self.samples_by_key.pop(target["key"], None)
            return

        self.samples_by_key[target["key"]] = sample
    
    def sample_location(
        self,
        latitude,
        longitude,
        altitude_msl_m,
    ):
        if self.probe is None:
            return None
    
        return self.probe_target(
            target={
                "x_index": None,
                "z_index": None,
                "latitude": latitude,
                "longitude": longitude,
            },
            altitude_msl_m=altitude_msl_m,
        )

    def probe_target(self, target, altitude_msl_m):
        try:
            local_x, local_y, local_z = xp.worldToLocal(
                target["latitude"],
                target["longitude"],
                altitude_msl_m,
            )
        except Exception as error:
            print(
                "[Updraft] World-to-local conversion failed "
                f"while probing: {error}"
            )
            return None

        try:
            probe_info = xp.probeTerrainXYZ(
                self.probe,
                local_x,
                local_y,
                local_z,
            )
        except Exception as error:
            print(
                "[Updraft] Terrain probe failed: "
                f"{error}"
            )
            return None

        if probe_info is None:
            return None

        if probe_info.result != xp.ProbeHitTerrain:
            return None

        try:
            _, _, terrain_elevation_msl_m = xp.localToWorld(
                probe_info.locationX,
                probe_info.locationY,
                probe_info.locationZ,
            )
        except Exception as error:
            print(
                "[Updraft] Local-to-world conversion failed "
                f"after probing: {error}"
            )
            return None

        return {
            "x_index": target["x_index"],
            "z_index": target["z_index"],
            "elevation_msl_m": terrain_elevation_msl_m,
            "normal_x": probe_info.normalX,
            "normal_y": probe_info.normalY,
            "normal_z": probe_info.normalZ,
            "is_wet": bool(probe_info.is_wet),
        }

    def update_cached_samples(self, aircraft_altitude_msl_m):
        self.samples = []

        for target in self.grid_targets:
            sample = self.samples_by_key.get(target["key"])

            if sample is not None:
                self.samples.append(sample)

        self.center_sample = self.find_center_sample(
            self.samples
        )

        if self.center_sample is None:
            self.available = False
            self.message = "Terrain probe found no valid terrain."
            self.clear_derived_values()
            return

        self.available = True

        self.derive_terrain_properties(
            aircraft_altitude_msl_m=aircraft_altitude_msl_m
        )

        if self.last_update_mode == "Full grid rebuild":
            self.message = (
                f"Full terrain-grid rebuild: "
                f"{len(self.samples)}/"
                f"{len(self.grid_targets)} valid samples."
            )
        else:
            self.message = (
                f"Incremental terrain refresh: "
                f"sample {self.last_sample_key}, "
                f"{len(self.samples)}/"
                f"{len(self.grid_targets)} cached."
            )

    def derive_terrain_properties(
        self,
        aircraft_altitude_msl_m,
    ):
        self.derived_agl_m = max(
            0.0,
            aircraft_altitude_msl_m
            - self.center_sample["elevation_msl_m"],
        )

        self.center_is_wet = self.center_sample["is_wet"]

        self.grid_is_all_water = bool(self.samples) and all(
            sample["is_wet"]
            for sample in self.samples
        )

        self.nearest_water_distance_m = (
            self.find_nearest_water_distance_m()
        )

        self.derive_slope_from_center_normal()
        self.derive_grid_gradient()

    def derive_slope_from_center_normal(self):
        normal_x = self.center_sample["normal_x"]
        normal_y = self.center_sample["normal_y"]
        normal_z = self.center_sample["normal_z"]

        horizontal_normal_magnitude = math.sqrt(
            (normal_x * normal_x)
            + (normal_z * normal_z)
        )

        self.slope_magnitude_degrees = math.degrees(
            math.atan2(
                horizontal_normal_magnitude,
                max(normal_y, 0.000001),
            )
        )

        if horizontal_normal_magnitude < 0.0001:
            self.slope_aspect_degrees = None
            return

        downhill_east = -normal_x
        downhill_north = normal_z

        self.slope_aspect_degrees = self.vector_to_bearing(
            east=downhill_east,
            north=downhill_north,
        )

    def derive_grid_gradient(self):
        sample_map = {
            (sample["x_index"], sample["z_index"]): sample
            for sample in self.samples
        }

        east_sample = sample_map.get((1, 0))
        west_sample = sample_map.get((-1, 0))
        south_sample = sample_map.get((0, 1))
        north_sample = sample_map.get((0, -1))

        if (
            east_sample is None
            or west_sample is None
            or south_sample is None
            or north_sample is None
        ):
            self.gradient_bearing_degrees = None
            self.ridge_line_bearing_degrees = None
            return

        elevation_gradient_east = (
            east_sample["elevation_msl_m"]
            - west_sample["elevation_msl_m"]
        ) / (2.0 * TERRAIN_GRID_SPACING_M)

        elevation_gradient_south = (
            south_sample["elevation_msl_m"]
            - north_sample["elevation_msl_m"]
        ) / (2.0 * TERRAIN_GRID_SPACING_M)

        elevation_gradient_north = -elevation_gradient_south

        gradient_magnitude = math.sqrt(
            (elevation_gradient_east ** 2)
            + (elevation_gradient_north ** 2)
        )

        if gradient_magnitude < 0.0001:
            self.gradient_bearing_degrees = None
            self.ridge_line_bearing_degrees = None
            return

        self.gradient_bearing_degrees = (
            self.vector_to_bearing(
                east=elevation_gradient_east,
                north=elevation_gradient_north,
            )
        )

        self.ridge_line_bearing_degrees = (
            self.gradient_bearing_degrees + 90.0
        ) % 360.0

    def find_nearest_water_distance_m(self):
        water_distances_m = []

        for sample in self.samples:
            if not sample["is_wet"]:
                continue

            distance_grid_units = math.sqrt(
                (sample["x_index"] ** 2)
                + (sample["z_index"] ** 2)
            )

            water_distances_m.append(
                distance_grid_units
                * TERRAIN_GRID_SPACING_M
            )

        if not water_distances_m:
            return None

        return min(water_distances_m)

    def vector_to_bearing(self, east, north):
        return (
            math.degrees(math.atan2(east, north))
            + 360.0
        ) % 360.0

    def clear_derived_values(self):
        self.derived_agl_m = None
        self.slope_magnitude_degrees = None
        self.slope_aspect_degrees = None
        self.gradient_bearing_degrees = None
        self.ridge_line_bearing_degrees = None
        self.center_is_wet = None
        self.grid_is_all_water = False
        self.nearest_water_distance_m = None

    def find_center_sample(self, samples):
        for sample in samples:
            if (
                sample["x_index"] == 0
                and sample["z_index"] == 0
            ):
                return sample

        return None