"""Net lift and sink around the glider, for the map's heat view.

Evaluates the same profiles the force backend applies, at every cell of
a grid centred on the glider, so the colours describe the force the
glider would feel there.
"""

import math

from .constants import (
    WAVE_ROTOR_FULL_AGL_M,
    WAVE_ROTOR_TOP_AGL_M,
    WAVE_ZONE_CORE_ALONG_FRACTION,
    WAVE_ZONE_CORE_CROSS_FRACTION,
)
from .thermal_map import core_lift_factor, thermal_intensity


def smoothstep(value):
    value = max(0.0, min(1.0, value))
    return value * value * (3.0 - 2.0 * value)


def _shape_at(shape, along_m):
    """Centreline cross offset and width factor of a zone shape at ``along_m``.

    Shape stations are ``(along_m, cross_m, width_factor)`` sorted by
    along, relative to the zone centre. Outside the station range the
    end station's values hold.
    """
    if along_m <= shape[0][0]:
        return shape[0][1], shape[0][2]

    # Stations are few (WaveMap.WAVE_SHAPE_MAX_STATIONS), so a scan
    # beats rebuilding an index list on every call: the heat view
    # evaluates this per grid cell.
    lower_station = shape[0]

    for upper_station in shape[1:]:
        if along_m < upper_station[0]:
            span = upper_station[0] - lower_station[0]

            if span <= 0.0:
                return upper_station[1], upper_station[2]

            fraction = (along_m - lower_station[0]) / span

            return (
                lower_station[1]
                + (upper_station[1] - lower_station[1]) * fraction,
                lower_station[2]
                + (upper_station[2] - lower_station[2]) * fraction,
            )

        lower_station = upper_station

    return shape[-1][1], shape[-1][2]


def _along_cross(zone, east_m, north_m):
    """Point in the zone frame: along the bearing, and across it."""
    relative_east = east_m - zone["center_relative_east_m"]
    relative_north = north_m - zone["center_relative_north_m"]
    bearing = math.radians(zone["bearing_degrees"])

    return (
        relative_east * math.sin(bearing)
        + relative_north * math.cos(bearing),
        relative_east * math.cos(bearing)
        - relative_north * math.sin(bearing),
    )


def _centreline_cross(zone, along, cross):
    """Cross distance to the zone centreline and the effective half width.

    Relative to the bent crest shape when the zone carries one;
    the straight axis and plain half width otherwise.
    """
    half_width = max(1.0, zone.get("half_width_m", 1.0))
    shape = zone.get("shape")

    if shape and len(shape) >= 2:
        cross_offset, width_factor = _shape_at(shape, along)
        return cross - cross_offset, half_width * max(0.05, width_factor)

    return cross, half_width


def zone_centreline_cross(zone, east_m=0.0, north_m=0.0):
    """``(cross_m, half_width_m)`` of a point relative to the centreline."""
    along, cross = _along_cross(zone, east_m, north_m)
    return _centreline_cross(zone, along, cross)


def rotor_across(zone, east_m=0.0, north_m=0.0):
    """Position across a rotor zone, -1 (upwind edge) to +1 (downwind).

    A shaped zone measures from its bent centreline at the point's
    along position; a shapeless zone keeps the wind projection from
    the zone centre.
    """
    wind_east = zone.get("wind_east", 0.0)
    wind_north = zone.get("wind_north", 0.0)
    shape = zone.get("shape")

    if shape and len(shape) >= 2:
        cross, half_width = zone_centreline_cross(zone, east_m, north_m)
        bearing = math.radians(zone["bearing_degrees"])
        # Cross unit (bearing + 90 degrees) projected on the wind: how
        # much of the centreline-relative cross distance is downwind.
        cross_wind = (
            math.cos(bearing) * wind_east
            - math.sin(bearing) * wind_north
        )
        across = cross * cross_wind / max(1.0, half_width)
    else:
        downwind_m = (
            (east_m - zone.get("center_relative_east_m", 0.0)) * wind_east
            + (north_m - zone.get("center_relative_north_m", 0.0))
            * wind_north
        )
        across = downwind_m / max(1.0, zone.get("half_width_m", 1.0))

    return max(-1.0, min(1.0, across))


def zone_containment_factor(zone, east_m=0.0, north_m=0.0):
    """How fully a wave zone covers a point (metres east/north of the glider).

    A zone carrying a ``shape`` (see ``WaveMap._band_shape``) contains a
    point relative to the bent crest centreline at that along position,
    with the half width scaled by the station width factor, instead of
    relative to the straight zone axis. Zones without a shape keep the
    plain rectangle.
    """
    along, cross = _along_cross(zone, east_m, north_m)
    half_length = max(1.0, zone.get("half_length_m", 1.0))
    cross, half_width = _centreline_cross(zone, along, cross)

    if abs(along) >= half_length or abs(cross) >= half_width:
        return 0.0

    # Full strength in a flat core, fading only towards the edges.
    along_fade = 1.0 - smoothstep(
        (abs(along) / half_length - WAVE_ZONE_CORE_ALONG_FRACTION)
        / (1.0 - WAVE_ZONE_CORE_ALONG_FRACTION)
    )
    cross_fade = math.cos(
        0.5
        * math.pi
        * max(
            0.0,
            (abs(cross) / half_width - WAVE_ZONE_CORE_CROSS_FRACTION)
            / (1.0 - WAVE_ZONE_CORE_CROSS_FRACTION),
        )
    )

    return along_fade * cross_fade


def edge_fade_start_m(candidate, settings):
    fraction = candidate.get("edge_fade_fraction")

    if fraction is None:
        return settings.force_core_edge_fade_start_m

    return candidate.get("core_radius_m", 220.0) * fraction


def thermal_field(thermal_map, settings, range_m, cell_m):
    """Vertical speed (m/s) per grid cell from thermal cores and sink rings.

    Where any core covers a cell the strongest core wins; elsewhere the
    strongest sink does, as in the force backend.
    """
    cells_per_side = int(math.ceil(2.0 * range_m / cell_m))
    half = cells_per_side / 2.0
    lift = {}
    sink = {}

    for candidate in thermal_map.candidates:
        if candidate.get("status") != "Eligible":
            continue

        base = thermal_intensity(candidate)

        if base <= 0.0:
            continue

        east_m = candidate.get("relative_east_m", 0.0)
        north_m = candidate.get("relative_north_m", 0.0)
        core_radius_m = candidate.get("core_radius_m", 220.0)
        sink_inner_m = candidate.get("sink_ring_inner_radius_m", 300.0)
        sink_outer_m = candidate.get("sink_ring_outer_radius_m", 500.0)
        reach_m = max(core_radius_m, sink_outer_m)
        fade_start_m = edge_fade_start_m(candidate, settings)
        sink_fraction = (
            candidate.get("sink_strength_fraction")
            or settings.force_sink_strength_fraction
        )
        first_column = int(math.floor((east_m - reach_m) / cell_m + half))
        last_column = int(math.floor((east_m + reach_m) / cell_m + half))
        first_row = int(math.floor((north_m - reach_m) / cell_m + half))
        last_row = int(math.floor((north_m + reach_m) / cell_m + half))

        for column in range(max(0, first_column), min(cells_per_side - 1, last_column) + 1):
            cell_east = (column + 0.5 - half) * cell_m

            for row in range(max(0, first_row), min(cells_per_side - 1, last_row) + 1):
                cell_north = (row + 0.5 - half) * cell_m
                distance = math.hypot(cell_east - east_m, cell_north - north_m)

                if distance < core_radius_m:
                    value = (
                        settings.thermal_strength_mps
                        * base
                        * core_lift_factor(
                            distance,
                            core_radius_m,
                            fade_start_m,
                        )
                    )

                    if value > lift.get((column, row), 0.0):
                        lift[(column, row)] = value
                elif sink_inner_m < distance < sink_outer_m:
                    value = -(
                        settings.thermal_strength_mps
                        * sink_fraction
                        * base
                        * math.sin(
                            math.pi
                            * (distance - sink_inner_m)
                            / (sink_outer_m - sink_inner_m)
                        )
                    )

                    if value < sink.get((column, row), 0.0):
                        sink[(column, row)] = value

    field = dict(sink)
    field.update(lift)
    return field


def wave_field(wave_map, settings, aircraft_agl_m, range_m, cell_m):
    """Vertical speed (m/s) per grid cell from wave bands and rotor zones."""
    if wave_map is None:
        return {}

    altitude_factor = getattr(wave_map, "altitude_factor", 1.0)
    bands = list(getattr(wave_map, "wave_bands", ()))
    rotors = list(getattr(wave_map, "rotor_zones", ()))

    if altitude_factor <= 0.0 or not (bands or rotors):
        return {}

    cells_per_side = int(math.ceil(2.0 * range_m / cell_m))
    half = cells_per_side / 2.0
    rotor_height_factor = (
        1.0
        - smoothstep(
            (aircraft_agl_m - WAVE_ROTOR_FULL_AGL_M)
            / (WAVE_ROTOR_TOP_AGL_M - WAVE_ROTOR_FULL_AGL_M)
        )
        if settings.wave_rotor_enabled
        else 0.0
    )
    field = {}

    for column in range(cells_per_side):
        cell_east = (column + 0.5 - half) * cell_m

        for row in range(cells_per_side):
            cell_north = (row + 0.5 - half) * cell_m
            best = 0.0

            for band in bands:
                factor = zone_containment_factor(band, cell_east, cell_north)

                if factor <= 0.0:
                    continue

                value = (
                    (1.0 if band["kind"] == "Lift" else -1.0)
                    * settings.wave_strength_mps
                    * band.get("strength", 0.0)
                    * factor
                )

                if abs(value) > abs(best):
                    best = value

            if rotor_height_factor > 0.0:
                for zone in rotors:
                    factor = zone_containment_factor(zone, cell_east, cell_north)

                    if factor <= 0.0:
                        continue

                    across = rotor_across(zone, cell_east, cell_north)
                    value = (
                        -settings.wave_strength_mps
                        * settings.wave_rotor_strength_fraction
                        * math.sin(0.5 * math.pi * across)
                        * factor
                        * zone.get("strength", 0.0)
                        * rotor_height_factor
                    )

                    if abs(value) > abs(best):
                        best = value

            if best:
                field[(column, row)] = best * altitude_factor

    return field


def lift_field(
    thermal_map,
    wave_map,
    settings,
    aircraft_agl_m,
    range_m,
    cell_m,
):
    """Net vertical speed per cell: thermal and wave forces add up."""
    field = thermal_field(thermal_map, settings, range_m, cell_m)

    for cell, value in wave_field(
        wave_map,
        settings,
        aircraft_agl_m,
        range_m,
        cell_m,
    ).items():
        field[cell] = field.get(cell, 0.0) + value

    return field
