"""Plain-language reasons for the lift (or lack of it) around the glider.

Each function returns a list of (level, text) pairs for the control panel.
Level is "ok", "warn" or "bad"; "info" is a neutral note. Pure logic, no
imgui, so it can be tested without the simulator.
"""

from .constants import (
    WAVE_MIN_CROSSWIND_ANGLE_DEGREES,
    WAVE_MIN_CROSSWIND_MPS,
)

LOW_ENVIRONMENT_FACTOR = 0.6
LOW_ALTITUDE_FACTOR = 0.5
LOW_VERTICAL_FACTOR = 0.5

THERMAL_REJECTIONS = (
    ("weather unavailable", "Weather data is not available yet."),
    ("solar data unavailable", "Sun position is not available yet."),
    ("sun below", "The sun is too low to heat the ground."),
    ("precipitation", "Rain: no thermals form under precipitation."),
    ("cumulonimbus", "Thunderstorm lift is switched off."),
    ("overcast", "Overcast sky: the sun cannot heat the ground."),
)

WAVE_ENVIRONMENT_REASONS = (
    ("weather unavailable", "Weather data is not available yet."),
    ("precipitation", "Rain stops wave lift."),
    ("cumulonimbus", "Thunderstorms stop wave lift."),
    ("convective climb", "Thermals are active; wave lift is held off."),
    ("collecting wind", "Measuring the wind; wave lift starts shortly."),
    ("wind history", "Measuring the wind; wave lift starts shortly."),
    ("wind speed spread", "Wind speed is too gusty for a wave."),
    ("wind direction spread", "Wind direction keeps changing: no steady wave."),
)


def explain_thermals(
    settings,
    aircraft_state,
    thermal_map,
    weather_state,
    cloud_radar,
):
    if not settings.master_enabled:
        return [("bad", "Updraft is switched off.")]

    if not settings.thermals_enabled:
        return [("bad", "Thermal lift is switched off in settings.")]

    lines = []
    candidates = thermal_map.candidates

    if getattr(aircraft_state, "paused", False) or getattr(
        aircraft_state, "replay", False
    ):
        lines.append(("warn", "Simulator is paused or in replay."))

    agl_m = getattr(aircraft_state, "agl_m", None)

    if agl_m is not None and agl_m < settings.force_minimum_agl_m:
        lines.append(
            (
                "bad",
                f"Too low: lift starts {settings.force_minimum_agl_m:.0f} m "
                "above the ground.",
            )
        )

    status = candidates[0]["status"] if candidates else "Eligible"

    if status != "Eligible":
        lines.append(("bad", _thermal_rejection(status)))
        return lines

    cloud = thermal_map.assess_overhead_cloud(
        cloud_radar,
        weather_state,
        settings,
    )
    thermal_lines, inside = _nearest_thermal(candidates)

    if cloud is not None:
        works, reason = cloud

        if works:
            lines.append(("ok", "Working cloud overhead: thermal below it."))
        elif not inside:
            # Inside a thermal the cloud is irrelevant: a terrain thermal
            # lifts under a cloud that makes none of its own.
            lines.append(("bad", f"No thermal under this cloud. {reason}"))

    lines.extend(thermal_lines)
    return lines


def _thermal_rejection(status):
    lowered = status.lower()

    for key, text in THERMAL_REJECTIONS:
        if key in lowered:
            return text

    return "Conditions do not allow thermals right now."


def _nearest_thermal(candidates):
    if not candidates:
        return [("info", "No thermal found near you yet.")], False

    nearest = min(candidates, key=lambda item: item.get("distance_m", 0.0))
    distance_m = nearest.get("distance_m", 0.0)
    core_m = nearest.get("core_radius_m", 0.0)
    ring_m = nearest.get("sink_ring_outer_radius_m", 0.0)

    if distance_m > max(core_m, ring_m):
        return (
            [("info", f"Nearest thermal is {distance_m:.0f} m away.")],
            False,
        )

    lines = []
    phase = nearest.get("lifecycle_phase")
    percent = nearest.get("lifecycle_factor", 0.0) * 100.0

    if distance_m > core_m:
        lines.append(("warn", "You are in the sinking air around a thermal."))
    elif phase == "Dormant":
        lines.append(("bad", "This thermal is resting: no lift right now."))
    elif phase == "Decaying":
        lines.append(
            ("warn", f"This thermal is dying out ({percent:.0f}% left).")
        )
    elif phase == "Growing":
        lines.append(
            ("warn", f"This thermal is still building ({percent:.0f}%).")
        )
    else:
        lines.append(("ok", "You are in a thermal at full strength."))

    height = nearest.get("thermal_height_agl_m")
    maximum = nearest.get("max_height_agl_m")

    if (
        distance_m <= core_m
        and height is not None
        and maximum
        and height / maximum > 0.85
    ):
        lines.append(("warn", "Near the top of the thermal: lift fades."))

    if nearest.get("environment_factor", 1.0) < LOW_ENVIRONMENT_FACTOR:
        lines.append(("warn", "Weak sun or cool ground: thermals are weak."))

    return lines, distance_m <= core_m


def explain_waves(settings, wave_map, force_backend=None):
    if not settings.master_enabled:
        return []

    if not settings.wave_force_enabled:
        return [("bad", "Wave lift is switched off in settings.")]

    sources = [
        source
        for source in wave_map.regional_sources
        if not source.get("removing", False)
    ]

    if not sources:
        total = len(wave_map.regional_keys)
        scanned = sum(
            wave_map.regional_cells[key]["attempted"]
            for key in wave_map.regional_keys
        )

        if total and scanned < total:
            return [("info", "Scanning the terrain for ridges...")]

        return [("info", "No ridge nearby that could make a wave.")]

    if not wave_map.environment_eligible:
        return [("bad", _wave_environment(wave_map.environment_message))]

    source = max(
        sources,
        key=lambda item: (item.get("wind_eligible", False), item["strength"]),
    )

    if not source.get("wind_eligible", False):
        return [("bad", _wave_wind(wave_map, source))]

    lines = []

    if source.get("state") == "candidate":
        lines.append(("warn", "A wave is forming behind the ridge."))
    else:
        lines.append(_wave_position(force_backend))

    if wave_map.altitude_factor < LOW_ALTITUDE_FACTOR:
        lines.append(("warn", "Your altitude is not ideal: wave lift is weak."))

    return lines


def _wave_position(force_backend):
    """Where the glider is in the wave right now."""
    kind = getattr(force_backend, "wave_active_zone_kind", "None")
    strength = getattr(force_backend, "wave_active_strength_mps", 0.0)

    if getattr(force_backend, "rotor_active", False) or kind == "Rotor":
        return (
            "warn",
            "In rotor: expect turbulence; lift on the upwind side, sink on "
            "the downwind side.",
        )

    if kind == "Lift":
        return ("ok", f"In wave lift ({strength:+.1f} m/s).")

    if kind == "Sink":
        return ("bad", f"In wave sink ({strength:+.1f} m/s).")

    return (
        "info",
        "Wave active, but you are between its lift and sink zones.",
    )


def _wave_environment(message):
    for key, text in WAVE_ENVIRONMENT_REASONS:
        if message.startswith(key):
            return text

    return "Conditions do not allow a wave right now."


def _wave_wind(wave_map, source):
    if wave_map.wind_to_bearing_degrees is None:
        return "Wind is not available yet."

    if wave_map.wind_speed_mps < WAVE_MIN_CROSSWIND_MPS:
        return (
            f"No wave: wind is too weak ({wave_map.wind_speed_mps:.0f} of "
            f"{WAVE_MIN_CROSSWIND_MPS:.0f} m/s needed)."
        )

    angle = source.get("crosswind_angle_degrees")

    if angle is not None and angle < WAVE_MIN_CROSSWIND_ANGLE_DEGREES:
        return (
            "No wave: the wind does not cross the ridge at the right "
            "angle."
        )

    return "No wave: the wind is not suitable for this ridge."
