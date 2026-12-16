"""Plain-language reasons for the lift (or lack of it) around the glider.

Each function returns a list of (level, text) pairs for the control panel.
Level is "ok", "warn" or "bad"; "info" is a neutral note. Pure logic, no
imgui, so it can be tested without the simulator.

The explanations describe what the control panel actually draws. In the
normal map that is the net lift/sink heat field, so a thermal is only
mentioned when it is strong enough to colour a map cell. Developer mode
draws thermal candidates and wave geometry instead, so it can explain a
candidate that is drawn but currently lifts nothing.
"""

import math
import re
import time

from .constants import (
    WAVE_BAND_SPACING_MAX_M,
    WAVE_BAND_SPACING_MIN_M,
    WAVE_MIN_CROSSWIND_ANGLE_DEGREES,
    WAVE_MIN_CROSSWIND_MPS,
    WAVE_ROTOR_FULL_AGL_M,
    WAVE_ROTOR_TOP_AGL_M,
    WAVE_SOURCE_PROMOTION_CONFIDENCE,
    WAVE_SOURCE_PROMOTION_SECONDS,
    WAVE_WIND_HISTORY_SECONDS,
)
from .lift_map import (
    edge_fade_start_m,
    rotor_across,
    zone_containment_factor,
)
from .thermal_map import core_lift_factor, thermal_intensity

LOW_ENVIRONMENT_FACTOR = 0.6
LOW_ALTITUDE_FACTOR = 0.5
NEAR_TOP_FRACTION = 0.85
# The heat map skips cells weaker than this share of the thermal strength
# setting. Explanations use the same cutoff so they never describe a thermal
# the map does not draw.
VISIBLE_LIFT_FRACTION = 0.04
WAVE_BETWEEN_ZONE_FRACTION = 0.12
# A nearest-zone/thermal distance (and direction) is only worth stating
# when the thing is actually on the map: within the diagnostic map's
# half-range of the glider (ui.DIAGNOSTIC_MAP_RANGE_M), on top of the
# strength visibility threshold above.
VISIBLE_RANGE_M = 4000.0
# The nearest lift is still reported beyond the map's range: a wave
# whose lenticular cloud is visible in the sim ahead of the glider
# must not be denied by the panel. Beyond this the wave is out of
# sight in every view and "no wave nearby" is plainly true.
REPORT_RANGE_M = 12000.0
COMPASS_POINTS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
# A no-wave reason (no ridge / too little wind / wave forming) is only
# replaced once the different reason has persisted this long. The raw
# predicates behind those reasons (scan completion, wind eligibility,
# source promotion) flip within seconds of each other while a wave
# establishes or decays, and swapping the pilot-facing reason on every
# flip reads as the wave itself hopping about. The first reason after
# a reset shows immediately; established states are held.
EXPLAIN_STATE_CONFIRM_SECONDS = 10.0


def _compass_direction(east_m, north_m):
    """8-wind compass point for a relative position (N/NE/E/...)."""
    bearing_degrees = (math.degrees(math.atan2(east_m, north_m)) + 360.0) % 360.0
    return COMPASS_POINTS[int((bearing_degrees + 22.5) // 45.0) % 8]


def _point_on_map(east_m, north_m, heading_degrees=None):
    """Whether a point falls on the square diagnostic map.

    With a heading this is the rotated square the UI draws into; without
    one it falls back to the plain range circle.
    """
    if heading_degrees is None:
        return math.hypot(east_m, north_m) <= VISIBLE_RANGE_M

    radians = math.radians(heading_degrees)
    screen_east_m = east_m * math.cos(radians) - north_m * math.sin(radians)
    screen_north_m = north_m * math.cos(radians) + east_m * math.sin(radians)

    return (
        abs(screen_east_m) <= VISIBLE_RANGE_M
        and abs(screen_north_m) <= VISIBLE_RANGE_M
    )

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
    ("cumulonimbus", "Thunderstorms stop wave lift."),
    ("convective climb", "Thermals are active; wave lift is held off."),
    ("collecting wind", "Measuring the wind; wave lift starts shortly."),
    ("wind history", "Measuring the wind; wave lift starts shortly."),
    ("wind speed spread", "Wind speed keeps changing: no steady wave."),
    (
        "wind direction spread",
        "Wind keeps changing direction: no steady wave.",
    ),
)

SPEED_SPREAD_MESSAGE = re.compile(
    r"wind speed spread ([\d.]+) m/s; limit ([\d.]+) m/s"
)
DIRECTION_SPREAD_MESSAGE = re.compile(
    r"wind direction spread ([\d.]+) deg; limit ([\d.]+) deg"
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

    dev_mode = bool(getattr(settings, "dev_mode", False))
    lines = []
    candidates = list(getattr(thermal_map, "candidates", ()) or ())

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
    thermal_lines, inside, thermal_visible = _nearest_thermal(
        candidates,
        settings,
        dev_mode,
        heading_degrees=getattr(aircraft_state, "true_heading_degrees", None),
    )

    if cloud is not None:
        works, reason = cloud

        if works:
            # A working cloud is only worth mentioning when a thermal is
            # actually drawn below it; otherwise it contradicts the empty map.
            if thermal_visible:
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


def _thermal_base(candidate):
    """Share of the thermal strength setting at the core centre."""
    height = candidate.get("thermal_height_agl_m")
    maximum = candidate.get("max_height_agl_m")

    if height is None or not maximum:
        # Test fixtures and a candidate sampled before its first update may
        # not carry altitude data. Treat those as a full-strength core rather
        # than pretending the thermal is invisible.
        return max(
            0.0,
            float(candidate.get("lifecycle_factor", 1.0))
            * float(candidate.get("in_cloud_lift_factor", 1.0))
            * float(candidate.get("environment_factor", 1.0))
            * float(candidate.get("placement_quality", 1.0))
            * float(candidate.get("fade_factor", 1.0)),
        )

    return thermal_intensity(candidate)


def _thermal_top_fraction(candidate):
    height = candidate.get("thermal_height_agl_m")
    maximum = candidate.get("max_height_agl_m")

    if height is None or not maximum:
        return None

    return height / maximum


def _sink_ring_factor(distance_m, inner_m, outer_m):
    if not inner_m < distance_m < outer_m:
        return 0.0

    return math.sin(
        math.pi * (distance_m - inner_m) / (outer_m - inner_m)
    )


def _thermal_visible_threshold_mps(settings):
    """Smallest thermal value the normal heat map draws, in m/s.

    Mirrors ui.draw_lift_heat: a cell is drawn when its value reaches
    VISIBLE_LIFT_FRACTION of max(0.5, thermal_strength_mps). The 0.5
    floor keeps a zero strength setting from counting a zero lift as
    visible. Developer mode draws candidates at any strength.
    """
    return VISIBLE_LIFT_FRACTION * max(0.5, settings.thermal_strength_mps)


def _thermal_state(candidate, settings):
    distance_m = candidate.get("distance_m", 0.0)
    core_m = candidate.get("core_radius_m", 0.0)
    inner_m = candidate.get("sink_ring_inner_radius_m", 0.0)
    outer_m = candidate.get("sink_ring_outer_radius_m", 0.0)
    base = _thermal_base(candidate)
    bell = candidate.get("bell_lift_factor")

    if bell is None:
        bell = core_lift_factor(
            distance_m,
            core_m,
            edge_fade_start_m(candidate, settings),
        )

    ring = candidate.get("sink_ring_factor")

    if ring is None:
        ring = _sink_ring_factor(distance_m, inner_m, outer_m)

    sink_fraction = (
        candidate.get("sink_strength_fraction")
        or settings.force_sink_strength_fraction
    )
    strength_setting = max(0.0, settings.thermal_strength_mps)

    return {
        "candidate": candidate,
        "distance_m": distance_m,
        "base": base,
        "lift_strength": strength_setting * base * bell,
        "sink_strength": (
            -strength_setting * sink_fraction * base * ring
        ),
        "in_core": distance_m < core_m,
        "in_ring": inner_m < distance_m < outer_m,
        # Whether the core centre colours a heat-map cell (bell 1 there).
        "map_visible": (
            strength_setting * base
            >= _thermal_visible_threshold_mps(settings)
        ),
        "top_fraction": _thermal_top_fraction(candidate),
    }


def _nearest_thermal(candidates, settings, dev_mode, heading_degrees=None):
    if not candidates:
        return [("info", "No thermal found near you yet.")], False, False

    states = [_thermal_state(candidate, settings) for candidate in candidates]
    threshold = _thermal_visible_threshold_mps(settings)
    visible_lift = [
        state
        for state in states
        if state["in_core"] and state["lift_strength"] >= threshold
    ]
    visible_sink = [
        state
        for state in states
        if state["in_ring"] and -state["sink_strength"] >= threshold
    ]
    map_visible = any(state["map_visible"] for state in states)

    if dev_mode:
        # Developer mode draws every candidate circle, including one whose
        # lift has faded to nothing, so explain the candidate under the glider.
        local = [
            state
            for state in states
            if state["in_core"] or state["in_ring"]
        ]
        chosen = min(
            local or states,
            key=lambda state: state["distance_m"],
        )
        return (
            _thermal_lines(chosen, settings, dev_mode, heading_degrees),
            chosen["in_core"],
            bool(states),
        )

    if visible_lift:
        chosen = max(visible_lift, key=lambda state: state["lift_strength"])
        return _thermal_lines(chosen, settings, dev_mode, heading_degrees), True, True

    if visible_sink:
        chosen = max(visible_sink, key=lambda state: -state["sink_strength"])
        return _thermal_lines(chosen, settings, dev_mode, heading_degrees), False, True

    # Only a thermal strong enough to colour a heat-map cell is drawn
    # in the normal map (developer mode, handled above, draws every
    # candidate circle). A core candidate below that cutoff -- dormant,
    # faded at its top, dying, still growing, weak-environment, or at a
    # fading edge -- must not be described here; fall through to a
    # drawn thermal or "No thermal nearby." A drawn candidate whose
    # lift at the glider is below the cutoff (edge bell) still reaches
    # _thermal_lines and is explained there.
    local_core = [
        state
        for state in states
        if state["in_core"]
        and state["map_visible"]
        and state["candidate"].get("lifecycle_phase") != "Dormant"
    ]

    if local_core:
        chosen = min(local_core, key=lambda state: state["distance_m"])
        return (
            _thermal_lines(chosen, settings, dev_mode, heading_degrees),
            True,
            map_visible,
        )

    if map_visible:
        visible = [state for state in states if state["map_visible"]]
        chosen = min(visible, key=lambda state: state["distance_m"])
        return (
            _thermal_lines(chosen, settings, dev_mode, heading_degrees),
            False,
            True,
        )

    return [("info", "No thermal nearby.")], False, False


def _thermal_lines(state, settings, dev_mode, heading_degrees=None):
    candidate = state["candidate"]
    threshold = _thermal_visible_threshold_mps(settings)
    phase = candidate.get("lifecycle_phase")
    percent = candidate.get("lifecycle_factor", 0.0) * 100.0
    top = state["top_fraction"]
    weak_environment = (
        candidate.get("environment_factor", 1.0) < LOW_ENVIRONMENT_FACTOR
    )
    lift = state["lift_strength"]
    sink = state["sink_strength"]
    lines = []

    if state["in_core"]:
        if lift >= threshold:
            if phase == "Decaying":
                lines.append(
                    (
                        "warn",
                        f"This thermal is dying out ({percent:.0f}% left); "
                        f"{lift:.1f} m/s of lift here.",
                    )
                )
            elif phase == "Growing":
                lines.append(
                    (
                        "warn",
                        f"This thermal is still building ({percent:.0f}%); "
                        f"{lift:.1f} m/s of lift here.",
                    )
                )
            else:
                lines.append(("ok", f"In thermal lift ({lift:.1f} m/s)."))
        elif phase == "Dormant":
            # Only developer mode draws a resting thermal's candidate
            # circle; in the normal map it is not shown at all.
            if dev_mode:
                lines.append(
                    ("bad", "This thermal is resting: no lift right now.")
                )
            else:
                lines.append(("info", "No thermal nearby."))
        elif top is not None and top > NEAR_TOP_FRACTION:
            lines.append(
                (
                    "warn",
                    "Near the top of the thermal: its lift has faded out "
                    "here.",
                )
            )
        elif phase == "Decaying":
            lines.append(
                (
                    "warn",
                    f"This thermal has almost died out ({percent:.0f}% "
                    "left).",
                )
            )
        elif phase == "Growing":
            lines.append(
                ("warn", "This thermal is still too weak to show lift here.")
            )
        elif weak_environment:
            lines.append(
                (
                    "warn",
                    "Weak sun or cool ground: thermal lift is too weak to "
                    "show here.",
                )
            )
        elif dev_mode:
            lines.append(
                (
                    "info",
                    "Thermal lift here is below the map's display threshold.",
                )
            )
        else:
            lines.append(
                (
                    "info",
                    "You are at the fading edge of a thermal: no lift shown "
                    "here.",
                )
            )
    elif state["in_ring"]:
        if -sink >= threshold:
            lines.append(
                (
                    "warn",
                    f"In the sinking air around a thermal ({-sink:.1f} m/s "
                    "down).",
                )
            )
        elif dev_mode:
            lines.append(
                ("info", "The sink ring here is too weak to show on the map.")
            )
        else:
            lines.append(
                (
                    "info",
                    "No thermal lift or sink is shown at your position.",
                )
            )
    else:
        # Only state a distance/direction for a thermal that is actually
        # on the map; an off-map candidate is not visible to describe.
        east_m = candidate.get("relative_east_m")
        north_m = candidate.get("relative_north_m")

        if east_m is None or north_m is None:
            on_map = state["distance_m"] <= VISIBLE_RANGE_M
            direction = None
        else:
            on_map = _point_on_map(east_m, north_m, heading_degrees)
            direction = _compass_direction(east_m, north_m)

        if on_map:
            away = f"{state['distance_m']:.0f} m away"

            if direction is not None:
                away += f" to the {direction}"

            lines.append(("info", f"Nearest thermal is {away}."))
        else:
            lines.append(("info", "No thermal nearby."))

        return lines

    if state["in_core"] and lift >= threshold:
        if top is not None and top > NEAR_TOP_FRACTION:
            lines.append(("warn", "Near the top of the thermal: lift fades."))

        if weak_environment:
            lines.append(
                (
                    "warn",
                    "Weak sun or cool ground: thermal lift is reduced.",
                )
            )

    return lines


def _wave_visible_threshold_mps(settings):
    """Smallest wave value the normal heat map draws, in m/s.

    Mirrors the heat map's own cutoff (ui.LIFT_HEAT_MIN_FRACTION of the
    thermal-strength reference, the same 0.04 as VISIBLE_LIFT_FRACTION):
    below this a wave zone colours no cell, so the explainer must not
    describe it. Developer mode draws zone outlines at any strength, so
    it has no threshold.
    """
    return VISIBLE_LIFT_FRACTION * max(
        0.5, settings.thermal_strength_mps
    )


def _wave_zone_peak_visible(zone, settings, altitude_factor, dev_mode):
    """Whether a band's heat peak (containment 1 in its core) is drawn."""
    if dev_mode:
        return True

    peak_mps = abs(
        settings.wave_strength_mps
        * zone.get("strength", 0.0)
        * altitude_factor
    )

    return peak_mps >= _wave_visible_threshold_mps(settings)


def explain_waves(
    settings,
    wave_map,
    force_backend=None,
    aircraft_state=None,
):
    if not settings.master_enabled:
        return []

    if not settings.wave_force_enabled:
        return [("bad", "Wave lift is switched off in settings.")]

    dev_mode = bool(getattr(settings, "dev_mode", False))
    altitude_factor = getattr(wave_map, "altitude_factor", 1.0)
    bands = list(getattr(wave_map, "wave_bands", ()) or ())
    rotors = list(getattr(wave_map, "rotor_zones", ()) or ())
    kind = getattr(force_backend, "wave_active_zone_kind", "None")
    strength = getattr(force_backend, "wave_active_strength_mps", 0.0)
    rotor_active = getattr(force_backend, "rotor_active", False)
    lines = []

    if (bands or rotors) and altitude_factor <= 0.0:
        return [
            (
                "warn",
                "Your altitude is outside the wave's vertical extent: no "
                "wave lift.",
            )
        ]

    # In the normal (non-dev) map the wave is the heat field, which draws
    # nothing below its display fraction. A zone the force backend barely
    # touches at its edge must not be described as visible lift/sink.
    wave_visible = dev_mode or abs(strength) >= _wave_visible_threshold_mps(
        settings
    )

    if kind == "Lift" and wave_visible:
        lines.append(("ok", f"In wave lift ({strength:+.1f} m/s)."))
    elif kind == "Sink" and wave_visible:
        lines.append(("bad", f"In wave sink ({strength:+.1f} m/s)."))
    elif kind == "Rotor" or rotor_active:
        lines.append(_rotor_position(settings))
    else:
        zone = _wave_zone_at_glider(
            wave_map,
            settings,
            aircraft_state,
            dev_mode,
        )

        if zone is not None:
            lines.append(
                _wave_zone_position(zone, wave_map, settings)
            )
        elif bands or rotors:
            lines.append(
                _wave_outside_or_between(wave_map, settings, dev_mode)
            )
        else:
            return _debounced_wave_reason(
                wave_map, _wave_without_geometry(settings, wave_map, dev_mode)
            )

    if altitude_factor < LOW_ALTITUDE_FACTOR:
        lines.append(
            ("warn", "Your altitude is not ideal: wave lift is weak.")
        )

    return lines


def _rotor_position(settings):
    if not settings.wave_rotor_enabled:
        return (
            "warn",
            "Rotor is active, but rotor turbulence is switched off in "
            "settings.",
        )

    return (
        "warn",
        "In rotor: expect turbulence; lift on the upwind side, sink on "
        "the downwind side.",
    )


def _smoothstep(value):
    value = max(0.0, min(1.0, value))
    return value * value * (3.0 - (2.0 * value))


def _rotor_height_factor(aircraft_state, settings):
    if not settings.wave_rotor_enabled:
        return 0.0

    agl_m = getattr(aircraft_state, "agl_m", None)

    if agl_m is None:
        return 1.0

    return 1.0 - _smoothstep(
        (agl_m - WAVE_ROTOR_FULL_AGL_M)
        / (WAVE_ROTOR_TOP_AGL_M - WAVE_ROTOR_FULL_AGL_M)
    )


def _wave_zone_at_glider(wave_map, settings, aircraft_state, dev_mode):
    """The strongest drawn wave zone containing the glider, or None.

    In non-dev mode "drawn" means strong enough to colour the heat map
    cell at the glider; a zone merely touching the glider at its fading
    edge is not described.
    """
    altitude_factor = getattr(wave_map, "altitude_factor", 1.0)
    bands = list(getattr(wave_map, "wave_bands", ()) or ())
    rotors = list(getattr(wave_map, "rotor_zones", ()) or ())
    threshold_mps = (
        0.0 if dev_mode else _wave_visible_threshold_mps(settings)
    )
    best = None

    for band in bands:
        factor = zone_containment_factor(band, 0.0, 0.0)

        if factor <= 0.0:
            continue

        sign = 1.0 if band.get("kind") == "Lift" else -1.0
        value = (
            sign
            * settings.wave_strength_mps
            * band.get("strength", 0.0)
            * factor
            * altitude_factor
        )

        if abs(value) <= 0.0 or abs(value) < threshold_mps:
            continue

        if best is None or abs(value) > abs(best["strength"]):
            best = {
                "kind": band.get("kind", "Lift"),
                "strength": value,
            }

    if not (settings.wave_rotor_enabled or dev_mode):
        return best

    height_factor = _rotor_height_factor(aircraft_state, settings)

    if height_factor <= 0.0 and not dev_mode:
        return best

    for zone in rotors:
        factor = zone_containment_factor(zone, 0.0, 0.0)

        if factor <= 0.0:
            continue

        across = rotor_across(zone)
        profile = math.sin(0.5 * math.pi * across) * factor
        value = (
            -settings.wave_strength_mps
            * settings.wave_rotor_strength_fraction
            * profile
            * zone.get("strength", 0.0)
            * height_factor
            * altitude_factor
        )

        if abs(value) <= 0.0 and not dev_mode:
            continue

        if not dev_mode and abs(value) < threshold_mps:
            continue

        if best is None or abs(value) > abs(best["strength"]):
            best = {
                "kind": "Rotor",
                "strength": value,
                "height_factor": height_factor,
            }

    return best


def _wave_zone_position(zone, wave_map, settings):
    kind = zone["kind"]

    if not getattr(wave_map, "environment_eligible", True):
        reason = _wave_environment(
            getattr(wave_map, "environment_message", "")
        )
        label = {
            "Lift": "wave lift",
            "Sink": "wave sink",
            "Rotor": "rotor zone",
        }.get(kind, "wave zone")
        label = f"{label[0].upper()}{label[1:]}"

        return (
            "warn",
            f"{label} is shown here, but the wave gate is closed: {reason}",
        )

    if kind == "Rotor":
        if not settings.wave_rotor_enabled:
            return (
                "warn",
                "Rotor zone is shown here, but rotor turbulence is switched "
                "off in settings.",
            )

        if zone.get("height_factor", 1.0) <= 0.0:
            return (
                "warn",
                "Rotor zone is shown here, but you are above its turbulent "
                "layer.",
            )

        return _rotor_position(settings)

    if kind == "Lift":
        return ("ok", f"In wave lift ({zone['strength']:+.1f} m/s).")

    return ("bad", f"In wave sink ({zone['strength']:+.1f} m/s).")


def _wave_zone_distance(zone):
    bearing = math.radians(zone.get("bearing_degrees", 0.0))
    east = zone.get("center_relative_east_m", 0.0)
    north = zone.get("center_relative_north_m", 0.0)
    along = east * math.sin(bearing) + north * math.cos(bearing)
    cross = east * math.cos(bearing) - north * math.sin(bearing)
    half_length = max(1.0, zone.get("half_length_m", 1.0))
    half_width = max(1.0, zone.get("half_width_m", 1.0))

    return math.hypot(
        max(abs(along) - half_length, 0.0),
        max(abs(cross) - half_width, 0.0),
    )


def _nearest_wave_zone(wave_map, settings, dev_mode):
    """Nearest wave *lift* band (never a rotor, never sink).

    Rotors and sink bands sit between the lift bands, so counting
    them here reported a nearby rotor/sink as "the next wave" even
    with lift just beyond it. Outside the wave the pilot is looking
    for lift, so that is what gets a distance and direction. Sink
    and rotor position are described only when the glider is
    actually in one (see `_wave_zone_position`), or via the
    between-zones message.
    """
    best = None
    altitude_factor = getattr(wave_map, "altitude_factor", 1.0)
    bands = list(getattr(wave_map, "wave_bands", ()) or ())

    for band in bands:
        if band.get("kind") != "Lift":
            continue

        # In non-dev mode a band too weak to colour any heat cell is not
        # a wave the glider can see, however close its geometry is.
        if not _wave_zone_peak_visible(
            band, settings, altitude_factor, dev_mode
        ):
            continue

        distance_m = _wave_zone_distance(band)

        if best is None or distance_m < best["distance_m"]:
            best = {
                "distance_m": distance_m,
                "label": "wave lift",
                "kind": band.get("kind"),
                "direction": _compass_direction(
                    band.get("center_relative_east_m", 0.0),
                    band.get("center_relative_north_m", 0.0),
                ),
            }

    return best


def _visible_sink_nearby(wave_map, settings, dev_mode):
    """A visible sink band within map range (for the no-lift message)."""
    altitude_factor = getattr(wave_map, "altitude_factor", 1.0)

    for band in getattr(wave_map, "wave_bands", ()) or ():
        if band.get("kind") != "Sink":
            continue

        if _wave_zone_peak_visible(
            band, settings, altitude_factor, dev_mode
        ) and _wave_zone_distance(band) <= VISIBLE_RANGE_M:
            return True

    return False


def _source_crest_distance_m(wave_map, source):
    """Distance from the glider to a source's crest (0 if unknown)."""
    east_m = source.get("east_m")
    north_m = source.get("north_m")

    if east_m is None or north_m is None:
        return 0.0

    return math.hypot(
        east_m - getattr(wave_map, "aircraft_east_m", 0.0),
        north_m - getattr(wave_map, "aircraft_north_m", 0.0),
    )


def _candidate_is_imminent(wave_map, source):
    """A candidate close enough to promotion to call it forming.

    A candidate is a hypothesis, not a wave: most early candidates
    never promote, so claiming a wave is forming for any of them
    sets an expectation that then visibly breaks when the candidate
    dies. Only a candidate within reach of the promotion thresholds
    (confidence and age), wind-eligible and within map range, earns
    the word.
    """
    return (
        source.get("wind_eligible", False)
        and source.get("confidence", 0.0)
        >= 0.75 * WAVE_SOURCE_PROMOTION_CONFIDENCE
        and source.get("candidate_age_seconds", 0.0)
        >= 0.75 * WAVE_SOURCE_PROMOTION_SECONDS
        and _source_crest_distance_m(wave_map, source) <= VISIBLE_RANGE_M
    )


def _wave_is_forming(wave_map):
    """Evidence a wave is about to appear: an imminent candidate, or
    an active source already rendering in (render strength > 0 with
    a positive target) whose crest is close enough for its first
    band to reach the map."""
    for source in getattr(wave_map, "regional_sources", ()) or ():
        if source.get("removing", False):
            continue

        if source.get("state") == "candidate":
            if _candidate_is_imminent(wave_map, source):
                return True
        elif (
            source.get("state") == "active"
            and source.get("render_strength", 0.0) > 0.0
            and source.get("strength", 0.0) > 0.0
            and _source_crest_distance_m(wave_map, source)
            <= REPORT_RANGE_M + WAVE_BAND_SPACING_MAX_M
        ):
            return True

    return False


def _wave_outside_or_between(wave_map, settings, dev_mode):
    nearest = _nearest_wave_zone(wave_map, settings, dev_mode)

    if nearest is None and _wave_is_forming(wave_map):
        # Bands exist but are not yet visible (a wave rendering in):
        # say so instead of contradicting the forming message with
        # "no wave nearby" for the few seconds until they colour in.
        return ("info", "A wave is forming nearby.")

    if nearest is None or nearest["distance_m"] > REPORT_RANGE_M:
        # No visible lift within reporting range (too weak to colour
        # the heat map, or beyond where a wave can be seen at all).
        # If a sink band is drawn nearby, say plainly there is no
        # *lift* nearby rather than pointing at the sink as if it
        # were the wave sought.
        if _visible_sink_nearby(wave_map, settings, dev_mode):
            return ("info", "No wave lift nearby.")

        return ("info", "No wave nearby.")

    spacing_m = max(
        1.0,
        getattr(wave_map, "band_spacing_m", WAVE_BAND_SPACING_MIN_M),
    )
    altitude_factor = getattr(wave_map, "altitude_factor", 1.0)
    bands = list(getattr(wave_map, "wave_bands", ()) or ())
    kinds = {
        band.get("kind")
        for band in bands
        if _wave_zone_peak_visible(
            band, settings, altitude_factor, dev_mode
        )
    }

    if (
        nearest["distance_m"] <= spacing_m * WAVE_BETWEEN_ZONE_FRACTION
        and {"Lift", "Sink"}.issubset(kinds)
    ):
        return ("info", "You are between the wave's lift and sink zones.")

    return (
        "info",
        f"No wave here: nearest {nearest['label']} is "
        f"{nearest['distance_m']:.0f} m away to the {nearest['direction']}.",
    )


def _debounced_wave_reason(wave_map, lines):
    """Hold a no-wave reason until a different one has persisted.

    The displayed reason is state on the wave map (the first reason
    shows immediately). A different candidate reason must persist for
    EXPLAIN_STATE_CONFIRM_SECONDS before it replaces the displayed
    one; returning to the displayed reason clears the pending change.
    """
    candidate = tuple(lines)
    displayed = getattr(wave_map, "_explain_displayed_reason", None)
    now = time.monotonic()

    if displayed is None:
        wave_map._explain_displayed_reason = candidate
        wave_map._explain_pending_reason = None
        wave_map._explain_pending_since = None
        return lines

    if candidate == displayed:
        wave_map._explain_pending_reason = None
        wave_map._explain_pending_since = None
        return list(displayed)

    pending = getattr(wave_map, "_explain_pending_reason", None)
    pending_since = getattr(wave_map, "_explain_pending_since", None)

    if pending != candidate or pending_since is None:
        wave_map._explain_pending_reason = candidate
        wave_map._explain_pending_since = now
        return list(displayed)

    if now - pending_since >= EXPLAIN_STATE_CONFIRM_SECONDS:
        wave_map._explain_displayed_reason = candidate
        wave_map._explain_pending_reason = None
        wave_map._explain_pending_since = None
        return lines

    return list(displayed)


def _wave_without_geometry(settings, wave_map, dev_mode):
    sources = [
        source
        for source in getattr(wave_map, "regional_sources", ()) or ()
        if not source.get("removing", False)
    ]

    if not sources:
        keys = list(getattr(wave_map, "regional_keys", ()) or ())
        cells = getattr(wave_map, "regional_cells", {}) or {}
        scanned = sum(
            cells[key].get("attempted", False)
            for key in keys
            if key in cells
        )

        if keys and scanned < len(keys):
            return [("info", "Scanning the terrain for ridges...")]

        return [("info", "No ridge nearby that could make a wave.")]

    if not getattr(wave_map, "environment_eligible", False):
        return [
            (
                "bad",
                _wave_environment(
                    getattr(wave_map, "environment_message", "")
                ),
            )
        ]

    source = max(
        sources,
        key=lambda item: (
            item.get("wind_eligible", False),
            item.get("strength", 0.0),
        ),
    )

    if not source.get("wind_eligible", False):
        return [("bad", _wave_wind(wave_map, source))]

    if source.get("state") == "candidate":
        if not _candidate_is_imminent(wave_map, source):
            # An early candidate may never promote; do not call it
            # a forming wave. Plainly: no wave nearby (yet).
            return [("info", "No wave nearby.")]

        if dev_mode:
            return [("warn", "A wave is forming nearby.")]

        return [
            (
                "info",
                "No wave is shown yet: a wave is forming nearby.",
            )
        ]

    if _source_crest_distance_m(wave_map, source) > (
        REPORT_RANGE_M + WAVE_BAND_SPACING_MAX_M
    ):
        # Promoted, but too far away for any band to be seen:
        # do not claim a nearby active wave the pilot cannot see.
        return [("info", "No wave nearby.")]

    lines = [
        (
            "info",
            "No wave zone reaches you: the wave is active nearby.",
        )
    ]

    if getattr(wave_map, "altitude_factor", 1.0) < LOW_ALTITUDE_FACTOR:
        lines.append(
            ("warn", "Your altitude is not ideal: wave lift is weak.")
        )

    return lines


def _wave_environment(message):
    speed = SPEED_SPREAD_MESSAGE.match(message)

    if speed:
        return (
            f"Wind speed varied by {float(speed.group(1)):.1f} m/s over "
            f"the last {WAVE_WIND_HISTORY_SECONDS:.0f} s; the wave limit "
            f"is {float(speed.group(2)):.1f} m/s."
        )

    direction = DIRECTION_SPREAD_MESSAGE.match(message)

    if direction:
        return (
            f"Wind direction varied by {float(direction.group(1)):.0f} deg "
            f"over the last {WAVE_WIND_HISTORY_SECONDS:.0f} s; the wave "
            f"limit is {float(direction.group(2)):.0f} deg."
        )

    for key, text in WAVE_ENVIRONMENT_REASONS:
        if message.startswith(key):
            return text

    return "Conditions do not allow a wave right now."


def _wave_wind(wave_map, source):
    if wave_map.wind_to_bearing_degrees is None:
        return "Wind is not available yet."

    angle = source.get("crosswind_angle_degrees")

    if angle is not None and angle < WAVE_MIN_CROSSWIND_ANGLE_DEGREES:
        return (
            "No wave: the wind does not cross the ridge at the right "
            "angle."
        )

    # Eligibility is gated on the across-ridge component, matching
    # WaveMap._set_source_eligibility.
    across_mps = wave_map.wind_speed_mps

    if angle is not None:
        across_mps *= math.sin(math.radians(angle))

    if across_mps < WAVE_MIN_CROSSWIND_MPS:
        return (
            f"No wave: wind across the ridge is too weak "
            f"({across_mps:.0f} of {WAVE_MIN_CROSSWIND_MPS:.0f} m/s needed)."
        )

    return "No wave: the wind is not suitable for this ridge."
