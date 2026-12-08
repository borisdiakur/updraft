#!/usr/bin/env python3
"""Generate the lenticular cloud shape variants (OBJ + particle system).

The variants reuse the particle recipe of the hand-made cloud
`lenticular_particle`: the same two particle types (tint, alpha, emissive,
size curve), and for each of its four levels the same vertical spread,
initial puff size, lifetime, speed and particle count per square metre.
Only the footprint differs. A footprint is a union of box emitters (one
strip per row), repeated for each level at a smaller scale, so every
variant gets the same smooth, uniformly white body as the original.

    level   original emitters      here
    lower   lenticular_lower_*     base
    middle  lenticular_middle_*    body
    upper   lenticular_upper_*     crown
    core    lenticular_core_*      core  (large puffs that blend the rest)

Each shape is generated twice, as a main cloud and as a small, dim
companion, like `lenticular_particle` and `lenticular_particle_second`. The
companion copies the second cloud's recipe: 55% of the size, about a third
of the particles, smaller and much more translucent puffs.

A shape can consist of several parts. Each part shrinks around its own
centre, and small parts get smaller core puffs so that they do not merge
with their neighbours.

Local Z is the ridge-parallel long axis and local X is across the ridge.
The top of the cloud is at local Y = 0 and the body hangs below it.

Run from the repository root:

    python3 tools/generate_lenticular_variants.py
"""
import math
from pathlib import Path

OUTPUT_DIR = Path(__file__).resolve().parents[1] / "src" / "updraft" / "clouds"

TEXTURE = "lenticular_particle.png"
STRIP_WIDTH_M = 400.0
STRIP_OVERLAP = 1.1
SAMPLE_STEP_M = 50.0
MIN_RUN_M = 200.0
SCAN_HALF_EXTENT_M = 3200.0
MIN_EMIT_RATE = 0.1
PARTICLE_HEADROOM = 1.3

# Clouds are rounded off to at most this long-to-short ratio.
MAX_ELONGATION = 1.35

# Core puffs are sized for a part of about this area. Smaller parts get
# proportionally smaller core puffs, down to the minimum factor.
CORE_FULL_SIZE_AREA_M2 = 3.0e6
CORE_MIN_SIZE_FACTOR = 0.6

# Copied from lenticular_particle.pss and lenticular_particle_second.pss.
# A test checks that they still match.
RECIPES = {
    "main": {
        "suffix": "",
        "scale": 1.0,
        "density_factor": 1.0,
        "particle_types": (
            {
                "name": "lenticular_puff_upper",
                "tint": (1.00, 1.00, 1.00),
            },
            {
                "name": "lenticular_puff_base",
                "tint": (0.96, 0.97, 0.98),
            },
        ),
        "alpha": 0.055,
        "emissive": 0.08,
        "size_curve": (
            (0.00, 360.0),
            (0.05, 660.0),
            (0.90, 840.0),
            (1.00, 540.0),
        ),
    },
    # Footprint, vertical positions and vertical spread are 55% of the
    # main cloud. The emit rate is a third, which is about 10% more
    # particles per area because the footprint is smaller by 0.55 squared.
    "second": {
        "suffix": "_second",
        "scale": 0.55,
        "density_factor": 1.10,
        "particle_types": (
            {
                "name": "lenticular_puff_upper",
                "tint": (1.00, 0.985, 0.96),
            },
            {
                "name": "lenticular_puff_base",
                "tint": (0.76, 0.77, 0.79),
            },
        ),
        "alpha": 0.016,
        "emissive": 0.03,
        "size_curve": (
            (0.00, 195.0),
            (0.05, 360.0),
            (0.90, 450.0),
            (1.00, 285.0),
        ),
    },
}

# Bottom to top. "scale" shrinks the footprint relative to the base level
# and follows the footprints of the original emitters. "density" is
# particles per square metre of footprint, the mean over the original's
# overlapping long and wide emitters of that level.
LAYERS = (
    {
        "name": "base",
        "y": -118.0,
        "scale": 1.00,
        "type": 1,
        "dy": 8.0,
        "density": 1.64e-4,
        "initial_size": (0.75, 1.00),
        "speed": (0.005, 0.020),
        "heading": 2.0,
        "pitch": 1.0,
        "rotation": 3.0,
        "lifetime": (75.0, 112.0),
    },
    {
        "name": "body",
        "y": -60.0,
        "scale": 0.95,
        "type": 0,
        "dy": 28.0,
        "density": 1.71e-4,
        "initial_size": (0.92, 1.18),
        "speed": (0.004, 0.018),
        "heading": 2.0,
        "pitch": 1.0,
        "rotation": 2.0,
        "lifetime": (80.0, 120.0),
    },
    {
        "name": "crown",
        "y": -7.5,
        "scale": 0.58,
        "type": 0,
        "dy": 24.0,
        "density": 2.61e-4,
        "initial_size": (0.72, 0.97),
        "speed": (0.003, 0.015),
        "heading": 1.5,
        "pitch": 1.0,
        "rotation": 1.5,
        "lifetime": (75.0, 112.0),
    },
    {
        "name": "core",
        "y": -55.0,
        "scale": 0.50,
        "type": 0,
        "dy": 24.0,
        "density": 5.74e-4,
        "initial_size": (2.05, 2.55),
        "speed": (0.003, 0.012),
        "heading": 1.0,
        "pitch": 0.75,
        "rotation": 1.0,
        "lifetime": (80.0, 120.0),
    },
)


# Shapes ---------------------------------------------------------------
# Each shape is a function (u, v) -> bool. u is across the ridge (local X)
# and v is along it (local Z), both in metres.


def _ellipse(center_u, center_v, radius_u, radius_v):
    return lambda u, v: (
        ((u - center_u) / radius_u) ** 2
        + ((v - center_v) / radius_v) ** 2
        <= 1.0
    )


def _union(*shapes):
    return lambda u, v: any(shape(u, v) for shape in shapes)


def _lens(half_width, half_length):
    return lambda u, v: (
        abs(v) < half_length
        and abs(u)
        <= half_width * (1.0 - abs(v) / half_length) ** 0.75
    )


def _arc_piece(center_u, inner_radius, outer_radius, first, last):
    """Part of a circular band, between two angles (radians)."""

    def inside(u, v):
        radius = math.hypot(u - center_u, v)
        angle = math.atan2(v, u - center_u)
        return (
            inner_radius <= radius <= outer_radius
            and first <= angle <= last
        )

    return inside


def _wobbly(radius_u, radius_v, harmonics, rotation_degrees=0.0):
    """Ellipse with an uneven edge.

    `harmonics` is a list of (order, amplitude, phase); the edge radius is
    1 + sum(amplitude * sin(order * angle + phase)).
    """
    cosine = math.cos(math.radians(rotation_degrees))
    sine = math.sin(math.radians(rotation_degrees))

    def inside(u, v):
        x = (u * cosine + v * sine) / radius_u
        y = (-u * sine + v * cosine) / radius_v
        angle = math.atan2(y, x)
        edge = 1.0 + sum(
            amplitude * math.sin(order * angle + phase)
            for order, amplitude, phase in harmonics
        )
        return math.hypot(x, y) <= edge

    return inside


# Parts are (shape, offset across ridge, offset along ridge). An offset of
# None keeps the shape where it is defined. Offsets are relative to the
# middle of the whole cloud, which is recentred automatically.
SHAPES = {
    "ragged": {
        "description": "wide saucer with an uneven, lobed edge",
        "parts": (
            (
                _wobbly(
                    1250.0,
                    1450.0,
                    (
                        (2, 0.10, 0.4),
                        (3, 0.16, 1.7),
                        (5, 0.10, 2.9),
                        (7, 0.06, 0.8),
                    ),
                ),
                None,
                None,
            ),
        ),
    },
    "chain": {
        "description": "three uneven ovals in a row, zigzagging",
        "parts": (
            (
                _wobbly(560.0, 1050.0, ((3, 0.12, 0.5), (5, 0.07, 1.4))),
                -350.0,
                -2450.0,
            ),
            (
                _wobbly(700.0, 1250.0, ((2, 0.09, 1.0), (4, 0.08, 2.1))),
                250.0,
                0.0,
            ),
            (
                _wobbly(430.0, 800.0, ((3, 0.14, 2.3), (6, 0.06, 0.2))),
                -150.0,
                2250.0,
            ),
        ),
    },
    "comma": {
        "description": "round head with a curved, tapering tail",
        "parts": (
            (
                _union(
                    _ellipse(0.0, -600.0, 900.0, 1000.0),
                    _ellipse(500.0, 500.0, 620.0, 650.0),
                    _ellipse(1000.0, 1250.0, 430.0, 520.0),
                    _ellipse(1500.0, 1900.0, 280.0, 380.0),
                ),
                None,
                None,
            ),
        ),
    },
    "fragments": {
        "description": "a curved band broken into three pieces",
        "parts": (
            (_arc_piece(-2300.0, 1900.0, 2650.0, -0.98, -0.42), None, None),
            (_arc_piece(-2300.0, 1900.0, 2650.0, -0.20, 0.32), None, None),
            (_arc_piece(-2300.0, 1900.0, 2650.0, 0.54, 0.96), None, None),
        ),
    },
    "cluster": {
        "description": "a large lumpy cloud with two smaller ones nearby",
        "parts": (
            (
                _wobbly(1150.0, 1050.0, ((3, 0.15, 0.2), (5, 0.08, 1.0))),
                -200.0,
                100.0,
            ),
            (
                _wobbly(650.0, 800.0, ((2, 0.10, 0.9), (4, 0.08, 2.0))),
                1750.0,
                -900.0,
            ),
            (_ellipse(0.0, 0.0, 380.0, 450.0), -1350.0, 1550.0),
        ),
    },
    "lump": {
        "description": "long, tilted, irregular cloud",
        "parts": (
            (
                _wobbly(
                    700.0,
                    1800.0,
                    (
                        (2, 0.08, 1.1),
                        (3, 0.18, 0.3),
                        (4, 0.10, 2.2),
                        (6, 0.07, 1.9),
                    ),
                    rotation_degrees=25.0,
                ),
                None,
                None,
            ),
        ),
    },
    "pair": {
        "description": "two parallel ovals side by side, staggered",
        "parts": (
            (_ellipse(0.0, 0.0, 550.0, 1500.0), -800.0, -250.0),
            (_ellipse(0.0, 0.0, 500.0, 1250.0), 800.0, 300.0),
        ),
    },
    "tandem": {
        "description": "large lens with a small lens behind it",
        "parts": (
            (_lens(850.0, 2000.0), 0.0, -900.0),
            (_lens(500.0, 900.0), 150.0, 2150.0),
        ),
    },
    "satellite": {
        "description": "large round saucer with a small one off to the side",
        "parts": (
            (_ellipse(0.0, 0.0, 1250.0, 1250.0), -500.0, -350.0),
            (_ellipse(0.0, 0.0, 550.0, 550.0), 1350.0, 1100.0),
        ),
    },
    "stagger": {
        "description": "long oval and a shorter, offset oval beside it",
        "parts": (
            (_ellipse(0.0, 0.0, 650.0, 2200.0), -700.0, -300.0),
            (_ellipse(0.0, 0.0, 500.0, 1300.0), 700.0, 1100.0),
        ),
    },
}


def _centroid(inside):
    """Centroid and area of a shape, by sampling."""
    count = 0
    total_u = 0.0
    total_v = 0.0
    step = 100.0
    steps = int(SCAN_HALF_EXTENT_M * 1.5 / step)

    for u_index in range(-steps, steps + 1):
        for v_index in range(-steps, steps + 1):
            u = u_index * step
            v = v_index * step

            if inside(u, v):
                count += 1
                total_u += u
                total_v += v

    return total_u / count, total_v / count, count * step * step


def _placed_parts(shape):
    """Parts as (local shape centred on its own centroid, centre, area)."""
    placed = []

    for inside, offset_u, offset_v in shape["parts"]:
        center_u, center_v, area = _centroid(inside)

        def local(u, v, inside=inside, center_u=center_u, center_v=center_v):
            return inside(u + center_u, v + center_v)

        if offset_u is not None:
            center_u, center_v = offset_u, offset_v

        placed.append((local, center_u, center_v, area))

    total_area = sum(part[3] for part in placed)
    middle_u = sum(part[1] * part[3] for part in placed) / total_area
    middle_v = sum(part[2] * part[3] for part in placed) / total_area

    placed = [
        (local, center_u - middle_u, center_v - middle_v, area)
        for local, center_u, center_v, area in placed
    ]

    return _along_ridge(placed)


def _moments(placed):
    """Second moments (u*u, v*v, u*v) of a placed shape, by sampling."""
    step = 100.0
    steps = int(SCAN_HALF_EXTENT_M * 1.5 / step)
    count = 0
    sum_uu = sum_vv = sum_uv = 0.0

    for u_index in range(-steps, steps + 1):
        for v_index in range(-steps, steps + 1):
            u = u_index * step
            v = v_index * step

            if any(
                local(u - center_u, v - center_v)
                for local, center_u, center_v, _ in placed
            ):
                count += 1
                sum_uu += u * u
                sum_vv += v * v
                sum_uv += u * v

    return count, sum_uu, sum_vv, sum_uv


def _along_ridge(placed):
    """Turn the cloud so its long axis lies along the ridge (Z), and
    round it off if it is more elongated than MAX_ELONGATION.

    The cloud is rendered with its local Z on the crest. A shape whose
    long axis is tilted would otherwise look turned away from the crest.
    Rounding keeps the area and shortens only the along-ridge side.
    """
    count, sum_uu, sum_vv, sum_uv = _moments(placed)

    if not count:
        return placed

    # Angle of the long axis, measured from Z towards X.
    angle = 0.5 * math.atan2(2.0 * sum_uv, sum_vv - sum_uu)
    cos, sin = math.cos(angle), math.sin(angle)

    def turned(local):
        return lambda u, v: local(
            u * cos + v * sin,
            -u * sin + v * cos,
        )

    placed = [
        (
            turned(local),
            center_u * cos - center_v * sin,
            center_u * sin + center_v * cos,
            area,
        )
        for local, center_u, center_v, area in placed
    ]

    # Spread of the turned shape along (v) and across (u) the ridge.
    _, sum_uu, sum_vv, _ = _moments(placed)
    elongation = math.sqrt(sum_vv / sum_uu)

    if elongation <= MAX_ELONGATION:
        return placed

    factor = math.sqrt(elongation / MAX_ELONGATION)

    def rounded(local):
        return lambda u, v: local(u / factor, v * factor)

    return [
        (
            rounded(local),
            center_u * factor,
            center_v / factor,
            area,
        )
        for local, center_u, center_v, area in placed
    ]


def _runs(inside, scale):
    """Box emitters (center_u, center_v, half_u, half_v) filling a shape."""
    boxes = []
    strips = int(SCAN_HALF_EXTENT_M / STRIP_WIDTH_M)
    steps = int(SCAN_HALF_EXTENT_M / SAMPLE_STEP_M)

    for strip in range(-strips, strips + 1):
        center_u = strip * STRIP_WIDTH_M
        start = None

        for step in range(-steps, steps + 2):
            v = step * SAMPLE_STEP_M
            filled = step <= steps and inside(
                center_u / scale,
                v / scale,
            )

            if filled and start is None:
                start = v
            elif not filled and start is not None:
                end = v - SAMPLE_STEP_M

                if end - start >= MIN_RUN_M:
                    # Cut the run into near-square boxes, so no emitter
                    # is much longer than it is wide.
                    pieces = max(
                        1,
                        round((end - start) / STRIP_WIDTH_M),
                    )
                    piece = (end - start) / pieces

                    for index in range(pieces):
                        boxes.append(
                            (
                                center_u,
                                start + piece * (index + 0.5),
                                STRIP_WIDTH_M / 2.0 * STRIP_OVERLAP,
                                piece / 2.0 * STRIP_OVERLAP,
                            )
                        )

                start = None

    return boxes


# Text output ----------------------------------------------------------


def _keyframes(first, second=None):
    second = first if second is None else second
    return (
        "INTERP_MODE CUBIC_AVG\n"
        f"0.000000 {first:.6f} {second:.6f}\n"
        f"1.000000 {first:.6f} {second:.6f}\n"
        "END_KEYFRAME_TABLE\n"
    )


def _single_keyframes(value):
    return (
        "INTERP_MODE CUBIC_AVG\n"
        f"0.000000 {value:.6f}\n"
        f"1.000000 {value:.6f}\n"
        "END_KEYFRAME_TABLE\n"
    )


def _particle_text(particle, maximum, recipe):
    size_rows = "".join(
        f"{time:.6f} {size:.6f}\n" for time, size in recipe["size_curve"]
    )
    alpha = recipe["alpha"]
    red, green, blue = particle["tint"]

    return (
        "PARTICLE\n"
        f"NAME {particle['name']}\n"
        f"MAX_PARTICLES {maximum}\n"
        "BILLBOARD_MODE BILLBOARD\n"
        "BLEND_MODE BLEND\n"
        "TEX_CELLS_X 1\n"
        "TEX_CELLS_Y 1\n"
        "ANIM_CELL_START 0\n"
        "ANIM_CELL_COUNT 1\n"
        "ANIM_CELL_REPEAT 1\n"
        "ANIM_CELL_RANDOM 0\n"
        "ANIM_CELL_KF\n"
        "INTERP_MODE LINEAR\n"
        "0.000000 1.000000\n"
        "1.000000 1.000000\n"
        "END_KEYFRAME_TABLE\n"
        "SIZE_CURVE\n"
        "INTERP_MODE LINEAR\n"
        f"{size_rows}"
        "END_KEYFRAME_TABLE\n"
        "ALPHA_CURVE\n"
        "INTERP_MODE LINEAR\n"
        "0.000000 0.000000\n"
        f"0.050000 {alpha:.6f}\n"
        f"0.900000 {alpha:.6f}\n"
        "1.000000 0.000000\n"
        "END_KEYFRAME_TABLE\n"
        "LENGTH_CURVE\n"
        "INTERP_MODE CUBIC_AVG\n"
        "0.000000 0.100000\n"
        "1.000000 0.100000\n"
        "END_KEYFRAME_TABLE\n"
        "INTENSITY_CURVE\n"
        "INTERP_MODE CUBIC_AVG\n"
        "0.000000 1.000000\n"
        "1.000000 1.000000\n"
        "END_KEYFRAME_TABLE\n"
        "DIFFUSE 1.000000\n"
        "AMBIENT 1.000000\n"
        "EMISSIVE\n"
        f"{_single_keyframes(recipe['emissive'])}"
        "TINT\n"
        "INTERP_MODE CUBIC_AVG\n"
        f"0.000000 {red:.6f} {green:.6f} {blue:.6f}\n"
        f"1.000000 {red:.6f} {green:.6f} {blue:.6f}\n"
        "END_KEYFRAME_TABLE\n"
        "GRAVITY_CURVE\n"
        "INTERP_MODE LINEAR\n"
        "0.000000 0.000000\n"
        "1.000000 0.000000\n"
        "END_KEYFRAME_TABLE\n"
        "TURBULENCE\n"
        f"{_single_keyframes(0.0)}"
        "DRAG_CURVE\n"
        "INTERP_MODE LINEAR\n"
        "0.000000 1.000000\n"
        "1.000000 1.000000\n"
        "END_KEYFRAME_TABLE\n"
        "SPIN_CURVE\n"
        "INTERP_MODE LINEAR\n"
        "0.000000 0.000000\n"
        "1.000000 0.000000\n"
        "END_KEYFRAME_TABLE\n"
        "ELASTICITY\n"
        f"{_single_keyframes(0.0)}"
        "COLLISION_MODE NONE\n"
        "END_PARTICLE\n"
    )


def _emitter_text(name, layer, rate, half_u, half_v, size_factor):
    size_low, size_high = layer["initial_size"]
    size_low *= size_factor
    size_high *= size_factor
    ttl_low, ttl_high = layer["lifetime"]
    speed_low, speed_high = layer["speed"]
    heading = layer["heading"]
    pitch = layer["pitch"]
    rotation = layer["rotation"]

    return (
        "EMITTER\n"
        f"NAME {name}\n"
        "EMIT_MODE STREAM\n"
        "SUB_EMITTER\n"
        f"PARTICLE_TYPE {layer['type']}\n"
        f"EMIT_RATE\n{_keyframes(rate)}"
        f"INITIAL_SPEED\n{_keyframes(speed_low, speed_high)}"
        f"ROTATION_SPEED\n{_keyframes(0.0)}"
        f"INITIAL_HEADING\n{_keyframes(-heading, heading)}"
        f"INITIAL_PITCH\n{_keyframes(-pitch, pitch)}"
        f"DX\n{_keyframes(-half_u, half_u)}"
        f"DY\n{_keyframes(-layer['dy'], layer['dy'])}"
        f"DZ\n{_keyframes(-half_v, half_v)}"
        f"DLON\n{_keyframes(0.0)}"
        f"DLAT\n{_keyframes(0.0)}"
        f"DRAD\n{_keyframes(0.0)}"
        f"INITIAL_ROTATION\n{_keyframes(-rotation, rotation)}"
        f"INITIAL_SIZE\n{_keyframes(size_low, size_high)}"
        f"INITIAL_ALPHA\n{_keyframes(1.0)}"
        f"TIME_TO_LIVE\n{_keyframes(ttl_low, ttl_high)}"
        "HIDE_UNTIL_COLLIDE 0\n"
        "RANDOMIZE_ROLL 0\n"
        "THINNING 0.000000\n"
        "END_SUB_EMITTER\n"
        "DATAREFS 0\n"
        "END_EMITTER\n"
    )


def _core_size_factor(area_m2):
    return max(
        CORE_MIN_SIZE_FACTOR,
        min(1.0, math.sqrt(area_m2 / CORE_FULL_SIZE_AREA_M2)),
    )


def build_variant(shape_name, companion=False):
    """Return (obj_text, pss_text, emitters) for one shape.

    Each emitter is (name, layer, center_u, center_v, half_u, half_v). With
    `companion` the small, dim second cloud is built instead of the main one.
    """
    recipe = RECIPES["second" if companion else "main"]
    scale = recipe["scale"]
    shape = SHAPES[shape_name]
    parts = _placed_parts(shape)
    emitters = []
    live_by_type = [0.0] * len(recipe["particle_types"])
    pss_emitters = []
    obj_lines = []

    for main_layer in LAYERS:
        layer = dict(
            main_layer,
            y=main_layer["y"] * scale,
            dy=main_layer["dy"] * scale,
            scale=main_layer["scale"] * scale,
            density=main_layer["density"] * recipe["density_factor"],
        )
        mean_lifetime = sum(layer["lifetime"]) / 2.0
        index = 0

        for inside, offset_u, offset_v, area in parts:
            size_factor = (
                _core_size_factor(area) if layer["name"] == "core" else 1.0
            )

            for center_u, center_v, half_u, half_v in _runs(
                inside,
                layer["scale"],
            ):
                center_u += offset_u * scale
                center_v += offset_v * scale
                name = f"lenticular_{layer['name']}_{index:02d}"
                index += 1
                rate = max(
                    MIN_EMIT_RATE,
                    layer["density"]
                    * (2.0 * half_u)
                    * (2.0 * half_v)
                    / mean_lifetime,
                )
                live_by_type[layer["type"]] += rate * mean_lifetime
                emitters.append(
                    (name, layer, center_u, center_v, half_u, half_v)
                )
                pss_emitters.append(
                    _emitter_text(
                        name,
                        layer,
                        rate,
                        half_u,
                        half_v,
                        size_factor,
                    )
                )
                obj_lines.append(
                    f"EMITTER {name} {center_u:.1f} {layer['y']:.1f} "
                    f"{center_v:.1f} 0.0 0.0 0.0 0"
                )

    particles = "\n".join(
        _particle_text(
            particle,
            max(
                50,
                math.ceil(
                    live_by_type[index] * PARTICLE_HEADROOM / 50.0
                )
                * 50,
            ),
            recipe,
        )
        for index, particle in enumerate(recipe["particle_types"])
    )
    pss_text = (
        "A\n1200\nPARTICLE_SYSTEM\n\n"
        f"TEXTURE {TEXTURE}\n\n"
        f"{particles}\n"
        + "\n".join(pss_emitters)
        + "\nTEX_CELLS_X 1\nTEX_CELLS_Y 1\nDATAREFS 0\n"
        "END_PARTICLE_SYSTEM"
    )

    stem = f"lenticular_{shape_name}{recipe['suffix']}"
    pss_name = f"{stem}.pss"
    kind = (
        "small, dim second cloud, companion of lenticular_"
        f"{shape_name}.obj"
        if companion
        else f"{shape['description']}"
    )
    obj_text = (
        "A\n800\nOBJ\n\n"
        f"# Updraft lenticular cloud variant: {kind}.\n"
        "# Generated by tools/generate_lenticular_variants.py; edit the\n"
        "# generator, not this file.\n"
        "#\n"
        "# Same particle recipe as lenticular_particle"
        f"{recipe['suffix']}.obj, different\n"
        "# footprint. Local Z is the ridge-parallel long axis, local X is\n"
        "# across the ridge and local Y is vertical with the top at Y = 0.\n\n"
        f"TEXTURE {TEXTURE}\n"
        f"PARTICLE_SYSTEM {pss_name}\n\n"
        "POINT_COUNTS 0 0 0 0\n\n"
        "ATTR_LOD 0 12000\n\n"
        "ANIM_begin\n\n"
        + "\n".join(obj_lines)
        + "\n\nANIM_end\n"
    )

    return obj_text, pss_text, emitters


def main():
    for shape_name in SHAPES:
        for companion in (False, True):
            suffix = RECIPES["second" if companion else "main"]["suffix"]
            obj_text, pss_text, emitters = build_variant(
                shape_name,
                companion,
            )
            stem = f"lenticular_{shape_name}{suffix}"
            (OUTPUT_DIR / f"{stem}.obj").write_text(
                obj_text,
                encoding="ascii",
                newline="\n",
            )
            (OUTPUT_DIR / f"{stem}.pss").write_text(
                pss_text,
                encoding="ascii",
                newline="\n",
            )
            print(f"{stem}: {len(emitters)} emitters")


if __name__ == "__main__":
    main()
