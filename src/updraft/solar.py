"""Read-only solar-position helpers for simulated thermal eligibility."""
import math


def calculate_solar_position(
    latitude_degrees,
    longitude_degrees,
    day_index,
    local_time_seconds,
    zulu_time_seconds,
):
    """Return approximate apparent solar elevation and azimuth.

    ``day_index`` is X-Plane's zero-based local day of year. Local and Zulu
    clocks provide the UTC offset without consulting the host system clock.
    Azimuth is degrees clockwise from true north.
    """
    if not -90.0 <= latitude_degrees <= 90.0:
        return None
    if not -180.0 <= longitude_degrees <= 180.0:
        return None
    if not 0 <= day_index <= 365:
        return None
    if not 0.0 <= local_time_seconds < 86400.0:
        return None
    if not 0.0 <= zulu_time_seconds < 86400.0:
        return None

    local_hours = local_time_seconds / 3600.0
    utc_offset_seconds = (
        (local_time_seconds - zulu_time_seconds + 43200.0) % 86400.0
    ) - 43200.0
    utc_offset_hours = utc_offset_seconds / 3600.0
    day_of_year = day_index + 1
    gamma = (2.0 * math.pi / 365.0) * (
        day_of_year - 1 + ((local_hours - 12.0) / 24.0)
    )
    equation_of_time_minutes = 229.18 * (
        0.000075
        + (0.001868 * math.cos(gamma))
        - (0.032077 * math.sin(gamma))
        - (0.014615 * math.cos(2.0 * gamma))
        - (0.040849 * math.sin(2.0 * gamma))
    )
    declination_radians = (
        0.006918
        - (0.399912 * math.cos(gamma))
        + (0.070257 * math.sin(gamma))
        - (0.006758 * math.cos(2.0 * gamma))
        + (0.000907 * math.sin(2.0 * gamma))
        - (0.002697 * math.cos(3.0 * gamma))
        + (0.00148 * math.sin(3.0 * gamma))
    )
    true_solar_minutes = (
        local_time_seconds / 60.0
        + equation_of_time_minutes
        + (4.0 * longitude_degrees)
        - (60.0 * utc_offset_hours)
    ) % 1440.0
    hour_angle_radians = math.radians(
        (true_solar_minutes / 4.0) - 180.0
    )
    latitude_radians = math.radians(latitude_degrees)
    cosine_zenith = (
        math.sin(latitude_radians) * math.sin(declination_radians)
        + math.cos(latitude_radians)
        * math.cos(declination_radians)
        * math.cos(hour_angle_radians)
    )
    elevation_radians = math.asin(max(-1.0, min(1.0, cosine_zenith)))
    horizontal_sun_magnitude = max(math.cos(elevation_radians), 0.000001)
    azimuth_sine = (
        -math.sin(hour_angle_radians) * math.cos(declination_radians)
    ) / horizontal_sun_magnitude
    azimuth_cosine = (
        math.sin(declination_radians)
        - (math.sin(latitude_radians) * math.sin(elevation_radians))
    ) / (max(math.cos(latitude_radians), 0.000001) * horizontal_sun_magnitude)
    azimuth_degrees = (
        math.degrees(math.atan2(azimuth_sine, azimuth_cosine)) + 360.0
    ) % 360.0

    return {
        "day_of_year": day_of_year,
        "elevation_degrees": math.degrees(elevation_radians),
        "azimuth_degrees": azimuth_degrees,
        "declination_degrees": math.degrees(declination_radians),
        "equation_of_time_minutes": equation_of_time_minutes,
    }