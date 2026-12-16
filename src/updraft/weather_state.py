import math

from XPPython3 import xp

from .constants import (
    ENVIRONMENT_SAMPLE_INTERVAL_SECONDS,
    METERS_PER_DEGREE_LATITUDE,
    METERS_PER_NAUTICAL_MILE,
    NEARBY_WEATHER_SAMPLE_DISTANCE_NM,
    RIDGE_TOP_PROXY_AGL_M,
    SURFACE_WIND_SAMPLE_AGL_M,
    THERMAL_ATMOSPHERE_LAPSE_C_PER_M,
    WAVE_REPOSITION_JUMP_M,
    WAVE_WIND_HISTORY_SECONDS,
    WAVE_WIND_JUMP_DIRECTION_DEGREES,
    WAVE_WIND_JUMP_SPEED_MPS,
    WAVE_WIND_REFERENCE_ALTITUDE_TOLERANCE_M,
    WAVE_WIND_REFERENCE_DISTANCE_TOLERANCE_M,
    WEATHER_SAMPLE_FAILURE_GRACE_SECONDS,
)
from .solar import calculate_solar_position


class WeatherState:
    def __init__(self):
        self.available = False
        self.message = "Waiting for valid aircraft position."
        self.wind_direction_degrees = 0.0
        self.wind_speed_mps = 0.0
        self.temperature_c = 0.0
        self.surface_temperature_c = 0.0
        self.dewpoint_c = 0.0
        self.thermal_climb_mps = 0.0
        self.precipitation_rate_alt = 0.0
        self.precipitation_rate_base = 0.0
        self.precipitation_on_aircraft_ratio = 0.0
        self.precipitation_on_aircraft_ratio_dataref = xp.findDataRef(
            "sim/weather/aircraft/precipitation_on_aircraft_ratio"
        )
        self.cloud_layers = []
        self.nearby_samples = []
        self.vertical_wind_samples = []
        self.wave_wind_history = []
        self.wave_wind_history_age_seconds = 0.0
        self._wave_wind_jump_streak = 0
        self._wave_wind_baseline = None
        self.last_wave_wind_position = None
        self.last_wave_reference = None
        self.wave_reference = None
        self.ground_msl_m = 0.0
        self.surface_sample_msl_m = 0.0
        self.ridge_proxy_msl_m = 0.0
        self.time_since_update = ENVIRONMENT_SAMPLE_INTERVAL_SECONDS
        self.weather_failure_seconds = 0.0
        self.local_time_hours = 0.0
        self.local_time_seconds = 0.0
        self.local_day_index = None
        self.solar_available = False
        self.solar_elevation_degrees = None
        self.solar_azimuth_degrees = None
        self.solar_declination_degrees = None
        self.solar_day_of_year = None
        self.local_time_seconds_dataref = xp.findDataRef(
            "sim/time/local_time_sec"
        )
        self.zulu_time_seconds_dataref = xp.findDataRef(
            "sim/time/zulu_time_sec"
        )
        self.local_date_days_dataref = xp.findDataRef(
            "sim/time/local_date_days"
        )

    def update_if_due(
        self,
        latitude,
        longitude,
        altitude_msl_m,
        agl_m,
        elapsed_seconds,
    ):
        self.time_since_update += max(0.0, elapsed_seconds)
        if self.time_since_update < ENVIRONMENT_SAMPLE_INTERVAL_SECONDS:
            return
        sample_elapsed_seconds = self.time_since_update
        self.time_since_update = 0.0
        if not self.position_is_valid(latitude, longitude):
            self.available = False
            self.message = "Waiting for valid aircraft position."
            self.nearby_samples = []
            self.vertical_wind_samples = []
            self.weather_failure_seconds = 0.0
            self.clear_wave_wind_history()
            self.clear_solar_position()
            return
        self.read_weather(
            latitude,
            longitude,
            altitude_msl_m,
            agl_m,
            sample_elapsed_seconds,
        )

    def position_is_valid(self, latitude, longitude):
        return -90.0 <= latitude <= 90.0 and -180.0 <= longitude <= 180.0

    def update_precipitation_on_aircraft_ratio(self):
        if self.precipitation_on_aircraft_ratio_dataref is None:
            self.precipitation_on_aircraft_ratio = 0.0
            return
        self.precipitation_on_aircraft_ratio = max(
            0.0,
            min(
                1.0,
                xp.getDataf(self.precipitation_on_aircraft_ratio_dataref),
            ),
        )

    def update_local_time(self):
        if self.local_time_seconds_dataref is None:
            return
        self.local_time_seconds = (
            xp.getDataf(self.local_time_seconds_dataref) % 86400.0
        )
        self.local_time_hours = self.local_time_seconds / 3600.0

    def clear_solar_position(self):
        self.solar_available = False
        self.solar_elevation_degrees = None
        self.solar_azimuth_degrees = None
        self.solar_declination_degrees = None
        self.solar_day_of_year = None

    def clear_wave_wind_history(self):
        self.wave_wind_history = []
        self.wave_wind_history_age_seconds = 0.0
        self._wave_wind_jump_streak = 0
        self._wave_wind_baseline = None
        self.last_wave_wind_position = None
        self.last_wave_reference = None

    def update_solar_position(self, latitude, longitude):
        self.clear_solar_position()
        if (
            self.local_date_days_dataref is None
            or self.local_time_seconds_dataref is None
            or self.zulu_time_seconds_dataref is None
        ):
            return
        day_index = xp.getDatai(self.local_date_days_dataref)
        position = calculate_solar_position(
            latitude,
            longitude,
            day_index,
            self.local_time_seconds,
            xp.getDataf(self.zulu_time_seconds_dataref) % 86400.0,
        )
        if position is None:
            return
        self.local_day_index = day_index
        self.solar_day_of_year = position["day_of_year"]
        self.solar_elevation_degrees = position["elevation_degrees"]
        self.solar_azimuth_degrees = position["azimuth_degrees"]
        self.solar_declination_degrees = position["declination_degrees"]
        self.solar_available = True

    def read_weather(
        self,
        latitude,
        longitude,
        altitude_msl_m,
        agl_m,
        sample_elapsed_seconds,
    ):
        self.update_precipitation_on_aircraft_ratio()
        self.update_local_time()
        self.update_solar_position(latitude, longitude)
        aircraft_weather = self.get_weather_at_location(
            latitude,
            longitude,
            altitude_msl_m,
            "aircraft",
        )
        if aircraft_weather is None:
            self.weather_failure_seconds += max(
                0.0,
                sample_elapsed_seconds,
            )
            if (
                self.weather_failure_seconds
                < WEATHER_SAMPLE_FAILURE_GRACE_SECONDS
            ):
                # One missed query is not a weather change. Keep the last
                # report and the wind window, so a transient simulator
                # hiccup does not stop wave lift for 20-30 seconds.
                self.message = (
                    "Weather sample missed; keeping the last report."
                )
                return

            self.available = False
            self.message = "No local weather data available."
            self.nearby_samples = []
            self.vertical_wind_samples = []
            self.clear_wave_wind_history()
            return

        self.weather_failure_seconds = 0.0

        self.wind_direction_degrees = aircraft_weather.wind_dir_alt
        self.wind_speed_mps = aircraft_weather.wind_spd_alt
        self.temperature_c = aircraft_weather.temperature_alt
        self.dewpoint_c = aircraft_weather.dewpoint_alt
        self.thermal_climb_mps = aircraft_weather.thermal_climb
        self.precipitation_rate_alt = aircraft_weather.precip_rate_alt
        self.precipitation_rate_base = aircraft_weather.precip_rate
        self.cloud_layers = self.build_cloud_layers(aircraft_weather.cloud_layers)
        self.ground_msl_m = max(0.0, altitude_msl_m - max(0.0, agl_m))
        self.surface_temperature_c = (
            self.temperature_c
            + THERMAL_ATMOSPHERE_LAPSE_C_PER_M * max(0.0, agl_m)
        )
        self.surface_sample_msl_m = (
            self.ground_msl_m + SURFACE_WIND_SAMPLE_AGL_M
        )
        self.ridge_proxy_msl_m = self.ground_msl_m + RIDGE_TOP_PROXY_AGL_M
        self.nearby_samples = self.read_nearby_samples(
            latitude,
            longitude,
            altitude_msl_m,
        )
        self.vertical_wind_samples = self.read_vertical_wind_samples(
            latitude,
            longitude,
            altitude_msl_m,
            aircraft_weather,
        )
        self.record_wave_wind_sample(
            sample_elapsed_seconds,
            latitude,
            longitude,
        )
        self.available = True
        weather_message = (
            "Local detailed weather available."
            if aircraft_weather.detail_found
            else "Weather available; no nearby detailed report."
        )
        solar_message = (
            "Solar geometry unavailable."
            if not self.solar_available
            else (
                f"Solar elevation {self.solar_elevation_degrees:.1f} deg; "
                f"azimuth {self.solar_azimuth_degrees:.0f} deg."
            )
        )
        self.message = f"{weather_message} {solar_message}"

    def record_wave_wind_sample(
        self,
        elapsed_seconds,
        latitude,
        longitude,
    ):
        # The age clock advances even when no usable sample arrives, so a
        # stale history ages out instead of freezing forever.
        self.wave_wind_history_age_seconds += max(0.0, elapsed_seconds)
        sample = next(
            (
                item
                for item in self.vertical_wind_samples
                if item["label"] == "Wave reference"
            ),
            None,
        )
        if sample is None and self.wave_reference is None:
            sample = next(
                (
                    item
                    for item in self.vertical_wind_samples
                    if item["label"] == "Ridge proxy"
                ),
                None,
            )
        if sample is None:
            # Never mix the wind at the glider with the wind at the ridge:
            # the altitude difference alone would look like gustiness. A
            # missing sample at a known ridge also keeps the existing
            # window instead of jumping to a different measurement site.
            self.trim_wave_wind_history()
            return

        reference = None
        if sample["label"] == "Wave reference":
            reference = {
                "source_id": sample.get("reference_source_id"),
                "latitude": sample.get("reference_latitude"),
                "longitude": sample.get("reference_longitude"),
                "altitude_msl_m": sample.get("altitude_msl_m"),
            }

        if self._wave_reference_changed(reference):
            self.wave_wind_history = []
            self._wave_wind_jump_streak = 0
            self._wave_wind_baseline = None

        self.last_wave_reference = reference

        if self._wave_wind_position_jumped(latitude, longitude):
            self.wave_wind_history = []
            self._wave_wind_jump_streak = 0
            self._wave_wind_baseline = None

        self.last_wave_wind_position = (latitude, longitude)
        record = {
            "age_seconds": self.wave_wind_history_age_seconds,
            "wind_direction_degrees": (
                sample["wind_direction_degrees"] % 360.0
            ),
            "wind_speed_mps": max(0.0, sample["wind_speed_mps"]),
            "altitude_msl_m": sample.get("altitude_msl_m"),
            "label": sample["label"],
        }

        if self.wave_wind_history:
            baseline = self._wave_wind_baseline
            if baseline is None:
                baseline = self.wave_wind_history[-1]

            if self._wave_wind_jumped(baseline, record):
                self._wave_wind_jump_streak += 1

                if self._wave_wind_jump_streak >= 2:
                    # X-Plane reloads weather in steps: two samples in
                    # a row away from the last settled wind are a new
                    # regime, so restart the window instead of reporting
                    # the step itself as an unsteady wind. A single
                    # jumped sample is kept as an outlier (the gate's
                    # robust spread trims it), so one glitch — a sampler
                    # switching site for a second — cannot wipe a window
                    # that is otherwise establishing the wave gate.
                    self.wave_wind_history = []
                    self._wave_wind_jump_streak = 0
                    self._wave_wind_baseline = record
            else:
                self._wave_wind_jump_streak = 0
                self._wave_wind_baseline = record
        else:
            self._wave_wind_jump_streak = 0
            self._wave_wind_baseline = record

        self.wave_wind_history.append(record)
        self.trim_wave_wind_history()

    def _wave_wind_position_jumped(self, latitude, longitude):
        if self.last_wave_wind_position is None:
            return False

        last_latitude, last_longitude = self.last_wave_wind_position

        return self._horizontal_distance_m(
            {
                "latitude": last_latitude,
                "longitude": last_longitude,
            },
            {"latitude": latitude, "longitude": longitude},
        ) > WAVE_REPOSITION_JUMP_M

    @staticmethod
    def _horizontal_distance_m(first, second):
        if (
            first.get("latitude") is None
            or first.get("longitude") is None
            or second.get("latitude") is None
            or second.get("longitude") is None
        ):
            return 0.0

        north_m = (
            second["latitude"] - first["latitude"]
        ) * METERS_PER_DEGREE_LATITUDE
        east_m = (
            (second["longitude"] - first["longitude"])
            * METERS_PER_DEGREE_LATITUDE
            * math.cos(math.radians(second["latitude"]))
        )

        return math.hypot(east_m, north_m)

    def _wave_wind_jumped(self, previous, sample):
        if (
            abs(
                sample["wind_speed_mps"]
                - previous["wind_speed_mps"]
            )
            > WAVE_WIND_JUMP_SPEED_MPS
        ):
            return True

        return (
            self._angle_difference_degrees(
                sample["wind_direction_degrees"],
                previous["wind_direction_degrees"],
            )
            > WAVE_WIND_JUMP_DIRECTION_DEGREES
        )

    def _wave_reference_changed(self, reference):
        previous = self.last_wave_reference

        if reference is None or previous is None:
            return reference is not previous

        altitude = reference["altitude_msl_m"]
        previous_altitude = previous["altitude_msl_m"]

        if reference["source_id"] != previous["source_id"]:
            return True

        if (
            altitude is not None
            and previous_altitude is not None
            and abs(altitude - previous_altitude)
            > WAVE_WIND_REFERENCE_ALTITUDE_TOLERANCE_M
        ):
            return True

        return self._horizontal_distance_m(
            reference,
            previous,
        ) > WAVE_WIND_REFERENCE_DISTANCE_TOLERANCE_M

    @staticmethod
    def _angle_difference_degrees(first, second):
        return abs((first - second + 180.0) % 360.0 - 180.0)

    def trim_wave_wind_history(self):
        cutoff = (
            self.wave_wind_history_age_seconds
            - WAVE_WIND_HISTORY_SECONDS
        )
        self.wave_wind_history = [
            sample
            for sample in self.wave_wind_history
            if sample["age_seconds"] >= cutoff
        ]

    def get_weather_at_location(
        self,
        latitude,
        longitude,
        altitude_msl_m,
        label,
    ):
        try:
            return xp.getWeatherAtLocation(
                latitude,
                longitude,
                altitude_msl_m,
            )
        except Exception as error:
            print(
                f"[Updraft] Weather query failed at {label}: {error}"
            )
            return None

    def read_vertical_wind_samples(
        self,
        latitude,
        longitude,
        aircraft_altitude_msl_m,
        aircraft_weather,
    ):
        samples = [
            self.build_wind_sample(
                "Surface",
                self.surface_sample_msl_m,
                self.get_weather_at_location(
                    latitude,
                    longitude,
                    self.surface_sample_msl_m,
                    "surface",
                ),
            ),
            self.build_wind_sample(
                "Glider",
                aircraft_altitude_msl_m,
                aircraft_weather,
            ),
            self.build_wind_sample(
                "Ridge proxy",
                self.ridge_proxy_msl_m,
                self.get_weather_at_location(
                    latitude,
                    longitude,
                    self.ridge_proxy_msl_m,
                    "ridge proxy",
                ),
            ),
        ]
        samples.append(self.wave_reference_sample())

        return [sample for sample in samples if sample is not None]

    def wave_reference_sample(self):
        """Wind at the detected ridge, sampled wherever the glider is.

        X-Plane answers weather queries world-wide, so the wave gets the
        same reference wind whether the glider is already inside it or
        still approaching from outside.
        """
        reference = self.wave_reference

        if reference is None:
            return None

        sample = self.build_wind_sample(
            "Wave reference",
            reference["altitude_msl_m"],
            self.get_weather_at_location(
                reference["latitude"],
                reference["longitude"],
                reference["altitude_msl_m"],
                "wave reference",
            ),
        )

        if sample is not None:
            sample["reference_source_id"] = reference.get("source_id")
            sample["reference_latitude"] = reference["latitude"]
            sample["reference_longitude"] = reference["longitude"]

        return sample

    def build_wind_sample(self, label, altitude_msl_m, weather):
        if weather is None:
            return None
        return {
            "label": label,
            "altitude_msl_m": altitude_msl_m,
            "wind_direction_degrees": weather.wind_dir_alt,
            "wind_speed_mps": weather.wind_spd_alt,
        }

    def read_nearby_samples(self, latitude, longitude, altitude_msl_m):
        samples = []
        for label, sample_latitude, sample_longitude in (
            self.nearby_sample_locations(latitude, longitude)
        ):
            weather = self.get_weather_at_location(
                sample_latitude,
                sample_longitude,
                altitude_msl_m,
                label,
            )
            if weather is not None:
                samples.append(
                    {
                        "label": label,
                        "latitude": sample_latitude,
                        "longitude": sample_longitude,
                        "wind_direction_degrees": weather.wind_dir_alt,
                        "wind_speed_mps": weather.wind_spd_alt,
                        "thermal_climb_mps": weather.thermal_climb,
                    }
                )
        return samples

    def nearby_sample_locations(self, latitude, longitude):
        distance_m = (
            NEARBY_WEATHER_SAMPLE_DISTANCE_NM
            * METERS_PER_NAUTICAL_MILE
        )
        latitude_offset = distance_m / METERS_PER_DEGREE_LATITUDE
        longitude_scale = METERS_PER_DEGREE_LATITUDE * math.cos(
            math.radians(latitude)
        )
        longitude_offset = (
            0.0
            if abs(longitude_scale) < 1.0
            else distance_m / longitude_scale
        )
        return [
            ("North", latitude + latitude_offset, longitude),
            ("East", latitude, longitude + longitude_offset),
            ("South", latitude - latitude_offset, longitude),
            ("West", latitude, longitude - longitude_offset),
        ]

    def build_cloud_layers(self, cloud_layers):
        return [
            {
                "type": self.cloud_type_name(layer.cloud_type),
                "coverage_percent": layer.coverage * 100.0,
                "base_msl_m": layer.alt_base,
                "top_msl_m": layer.alt_top,
            }
            for layer in cloud_layers
            if layer.coverage > 0.0
        ]

    def cloud_type_name(self, cloud_type):
        return {
            0: "Cirrus",
            1: "Stratus",
            2: "Cumulus",
            3: "Cumulonimbus",
        }.get(int(round(cloud_type)), "Unknown cloud")