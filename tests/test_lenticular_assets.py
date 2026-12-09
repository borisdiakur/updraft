import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

import generate_lenticular_variants as generator
from updraft.constants import (
    LENTICULAR_CLOUD_NAMES,
    LENTICULAR_VARIANT_NAMES,
)

ASSET_DIR = ROOT / "src" / "updraft" / "clouds"
ORIGINAL = "particle"
ORIGINAL_SECOND = "particle_second"

# Every generated asset: each variant's main cloud and its dim companion.
STEMS = [
    stem
    for name in LENTICULAR_VARIANT_NAMES
    for stem in (name, f"{name}_second")
]


def original_for(stem):
    return ORIGINAL_SECOND if stem.endswith("_second") else ORIGINAL


def build(stem):
    if stem.endswith("_second"):
        return generator.build_variant(
            stem.removesuffix("_second"), companion=True
        )

    return generator.build_variant(stem)

# Number of separate parts of each shape.
PARTS = {
    "ragged": 1,
    "chain": 3,
    "comma": 1,
    "fragments": 3,
    "cluster": 3,
    "lump": 1,
    "pair": 2,
    "tandem": 2,
    "satellite": 2,
    "stagger": 2,
}

# Level of the original cloud and the layer that copies it.
LEVELS = (
    ("lower", "base"),
    ("middle", "body"),
    ("upper", "crown"),
    ("core", "core"),
)


def read(name, extension):
    return (ASSET_DIR / f"lenticular_{name}.{extension}").read_text()


def second_value(block, label):
    return float(
        re.search(
            rf"^{label}\n.*?\n0\.000000 \S+ (\S+)\n",
            block,
            flags=re.M | re.S,
        ).group(1)
    )


def pair_mean(block, label):
    low, high = re.search(
        rf"^{label}\n.*?\n0\.000000 (\S+) (\S+)\n",
        block,
        flags=re.M | re.S,
    ).groups()
    return (float(low) + float(high)) / 2.0


def particle_blocks(pss_text):
    return re.findall(
        r"^PARTICLE\n.*?^END_PARTICLE$",
        pss_text,
        flags=re.M | re.S,
    )


def without_maximum(block):
    return re.sub(r"^MAX_PARTICLES \d+\n", "", block, flags=re.M)


def parse_pss(text):
    particles = []

    for block in particle_blocks(text):
        particles.append(
            {
                "name": re.search(r"^NAME (\S+)$", block, re.M).group(1),
                "maximum": int(
                    re.search(r"^MAX_PARTICLES (\d+)$", block, re.M).group(1)
                ),
            }
        )

    emitters = {}

    for block in re.findall(
        r"^EMITTER\n(.*?)^END_EMITTER$",
        text,
        flags=re.M | re.S,
    ):
        name = re.search(r"^NAME (\S+)$", block, re.M).group(1)
        emitters[name] = {
            "type": int(
                re.search(r"^PARTICLE_TYPE (\d+)$", block, re.M).group(1)
            ),
            "rate": pair_mean(block, "EMIT_RATE"),
            "mean_lifetime": pair_mean(block, "TIME_TO_LIVE"),
            "half_x": second_value(block, "DX"),
            "half_y": second_value(block, "DY"),
            "half_z": second_value(block, "DZ"),
            "size": pair_mean(block, "INITIAL_SIZE"),
        }

    return particles, emitters


def parse_obj_emitters(text):
    return re.findall(
        r"^EMITTER\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s",
        text,
        flags=re.M,
    )


def emitter_boxes(name, layer_name):
    _, _, emitters = generator.build_variant(name)

    return [
        (center_u, center_v, half_u, half_v)
        for _, layer, center_u, center_v, half_u, half_v in emitters
        if layer["name"] == layer_name
    ]


def grouped_parts(boxes, tolerance_m=50.0):
    """Groups of boxes that touch or overlap each other."""
    parent = list(range(len(boxes)))

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for first in range(len(boxes)):
        for second in range(first + 1, len(boxes)):
            u1, v1, hu1, hv1 = boxes[first]
            u2, v2, hu2, hv2 = boxes[second]

            if (
                abs(u1 - u2) <= hu1 + hu2 + tolerance_m
                and abs(v1 - v2) <= hv1 + hv2 + tolerance_m
            ):
                parent[find(first)] = find(second)

    groups = {}
    for index, box in enumerate(boxes):
        groups.setdefault(find(index), []).append(box)
    return list(groups.values())


def connected_parts(boxes, tolerance_m=50.0):
    """Number of groups of boxes that touch or overlap each other."""
    return len(grouped_parts(boxes, tolerance_m))


def footprint_moments(boxes):
    """Return (axis_degrees_from_z, var_u, var_v) for a list of boxes."""
    import math

    weight = sum(4 * hu * hv for _, _, hu, hv in boxes)
    mean_u = sum(4 * hu * hv * cu for cu, _, hu, hv in boxes) / weight
    mean_v = sum(4 * hu * hv * cv for _, cv, hu, hv in boxes) / weight
    var_u = var_v = cov = 0.0

    for cu, cv, hu, hv in boxes:
        w = 4 * hu * hv
        var_u += w * ((cu - mean_u) ** 2 + hu * hu / 3)
        var_v += w * ((cv - mean_v) ** 2 + hv * hv / 3)
        cov += w * (cu - mean_u) * (cv - mean_v)

    axis = abs(math.degrees(0.5 * math.atan2(2 * cov, var_v - var_u)))
    return axis, var_u, var_v


def level_density(emitters, names, overlapping=False):
    """Live particles per square metre of footprint.

    The original cloud has a long and a wide box per level that overlap
    in the middle; their union is the footprint. The variants tile their
    footprint with boxes that do not overlap.
    """
    live = sum(
        emitters[name]["rate"] * emitters[name]["mean_lifetime"]
        for name in names
    )
    boxes = [
        (emitters[name]["half_x"], emitters[name]["half_z"])
        for name in names
    ]

    if overlapping:
        (x1, z1), (x2, z2) = boxes
        area = 4.0 * (x1 * z1 + x2 * z2 - min(x1, x2) * min(z1, z2))
    else:
        area = sum(4.0 * x * z for x, z in boxes)

    return live / area


class TestLenticularAssets(unittest.TestCase):
    def test_every_cloud_in_the_pool_has_a_main_and_a_dim_asset(self):
        for name in LENTICULAR_CLOUD_NAMES:
            for stem in (name, f"{name}_second"):
                for extension in ("obj", "pss"):
                    self.assertTrue(
                        (ASSET_DIR / f"lenticular_{stem}.{extension}").exists(),
                        f"{stem}.{extension}",
                    )

    def test_generator_and_constants_list_the_same_variants(self):
        self.assertEqual(
            set(generator.SHAPES),
            set(LENTICULAR_VARIANT_NAMES),
        )
        self.assertEqual(set(PARTS), set(LENTICULAR_VARIANT_NAMES))

    def test_committed_files_match_the_generator(self):
        for name in STEMS:
            obj_text, pss_text, _ = build(name)

            self.assertEqual(
                read(name, "obj"),
                obj_text,
                f"{name}.obj is stale; rerun the generator",
            )
            self.assertEqual(
                read(name, "pss"),
                pss_text,
                f"{name}.pss is stale; rerun the generator",
            )

    def test_shapes_have_the_expected_number_of_separate_parts(self):
        for name, parts in PARTS.items():
            for layer in ("base", "body"):
                self.assertEqual(
                    connected_parts(emitter_boxes(name, layer)),
                    parts,
                    f"{name}/{layer}",
                )

    def test_three_of_the_first_six_variants_have_three_parts(self):
        first_six = LENTICULAR_VARIANT_NAMES[:6]

        self.assertEqual(
            sum(1 for name in first_six if PARTS[name] == 3),
            3,
        )

    def test_clouds_and_parts_lie_along_the_ridge(self):
        for name in LENTICULAR_VARIANT_NAMES:
            for suffix in ("", "_second"):
                boxes = [
                    (cu, cv, hu, hv)
                    for _, layer, cu, cv, hu, hv in build(f"{name}{suffix}")[2]
                    if layer["name"] == "base"
                ]
                axis, var_u, var_v = footprint_moments(boxes)
                self.assertLess(axis, 30.0, f"{name}{suffix}")
                self.assertGreaterEqual(var_v, var_u, f"{name}{suffix}")

                if name == "satellite":
                    continue

                for part_index, part_boxes in enumerate(grouped_parts(boxes)):
                    part_axis, part_var_u, part_var_v = footprint_moments(
                        part_boxes
                    )
                    self.assertGreaterEqual(
                        part_var_v,
                        part_var_u * 0.95,
                        f"{name}{suffix} part {part_index}",
                    )
                    if part_var_v > part_var_u * 1.25:
                        self.assertLess(
                            part_axis,
                            20.0,
                            f"{name}{suffix} part {part_index}",
                        )

    def test_every_variant_has_a_distinct_footprint(self):
        footprints = {
            name: tuple(
                sorted(
                    (round(u), round(v), round(hu), round(hv))
                    for u, v, hu, hv in emitter_boxes(name, "base")
                )
            )
            for name in LENTICULAR_VARIANT_NAMES
        }

        self.assertEqual(len(set(footprints.values())), len(footprints))

    def test_obj_references_resolve_and_emitters_match_particle_system(self):
        for name in STEMS:
            obj_text = read(name, "obj")
            particles, emitters = parse_pss(read(name, "pss"))

            self.assertIn(f"PARTICLE_SYSTEM lenticular_{name}.pss", obj_text)
            texture = re.search(r"^TEXTURE (\S+)$", obj_text, re.M).group(1)
            self.assertTrue((ASSET_DIR / texture).exists())

            obj_names = [row[0] for row in parse_obj_emitters(obj_text)]
            self.assertTrue(obj_names)
            self.assertEqual(len(obj_names), len(set(obj_names)))
            self.assertEqual(set(obj_names), set(emitters))

            for emitter in emitters.values():
                self.assertLess(emitter["type"], len(particles))

    def test_particle_budget_covers_the_steady_state_population(self):
        for name in STEMS:
            particles, emitters = parse_pss(read(name, "pss"))
            live = [0.0] * len(particles)

            for emitter in emitters.values():
                live[emitter["type"]] += (
                    emitter["rate"] * emitter["mean_lifetime"]
                )

            for index, particle in enumerate(particles):
                self.assertGreaterEqual(particle["maximum"], live[index])
                self.assertLessEqual(particle["maximum"], 8000)

    def test_particle_types_are_identical_to_the_original_cloud(self):
        for name in STEMS:
            original = [
                without_maximum(block)
                for block in particle_blocks(read(original_for(name), "pss"))
            ]
            self.assertEqual(
                [
                    without_maximum(block)
                    for block in particle_blocks(read(name, "pss"))
                ],
                original,
                name,
            )

    def test_levels_follow_the_original_recipe(self):
        for name in STEMS:
            _, original = parse_pss(read(original_for(name), "pss"))
            _, emitters = parse_pss(read(name, "pss"))

            for original_level, layer in LEVELS:
                source = [
                    original[f"lenticular_{original_level}_long"],
                    original[f"lenticular_{original_level}_wide"],
                ]
                names = [
                    emitter_name
                    for emitter_name in emitters
                    if emitter_name.startswith(f"lenticular_{layer}_")
                ]
                copies = [emitters[emitter_name] for emitter_name in names]
                label = f"{name}/{layer}"
                original_density = level_density(
                    original,
                    [
                        f"lenticular_{original_level}_long",
                        f"lenticular_{original_level}_wide",
                    ],
                    overlapping=True,
                )

                self.assertEqual({c["type"] for c in copies}, {source[0]["type"]}, label)
                self.assertEqual({c["half_y"] for c in copies}, {source[0]["half_y"]}, label)
                self.assertAlmostEqual(
                    level_density(emitters, names),
                    original_density,
                    delta=original_density * 0.06,
                    msg=label,
                )
                source_size = sum(s["size"] for s in source) / 2.0
                sizes = [c["size"] for c in copies]

                if layer == "core":
                    # Small parts get smaller core puffs, see the generator.
                    self.assertLessEqual(max(sizes), source_size * 1.04, label)
                    self.assertGreaterEqual(
                        min(sizes),
                        source_size * generator.CORE_MIN_SIZE_FACTOR * 0.96,
                        label,
                    )
                else:
                    self.assertAlmostEqual(
                        min(sizes), source_size, delta=source_size * 0.04, msg=label
                    )
                    self.assertAlmostEqual(
                        max(sizes), source_size, delta=source_size * 0.04, msg=label
                    )
                source_lifetime = sum(s["mean_lifetime"] for s in source) / 2.0
                self.assertAlmostEqual(
                    sum(c["mean_lifetime"] for c in copies) / len(copies),
                    source_lifetime,
                    delta=source_lifetime * 0.05,
                    msg=label,
                )

    def test_parts_large_enough_get_the_original_core_puff_size(self):
        _, original = parse_pss(read(ORIGINAL, "pss"))
        full_size = (
            original["lenticular_core_long"]["size"]
            + original["lenticular_core_wide"]["size"]
        ) / 2.0

        for name in ("ragged", "lump", "stagger", "satellite"):
            _, emitters = parse_pss(read(name, "pss"))
            sizes = [
                emitter["size"]
                for emitter_name, emitter in emitters.items()
                if emitter_name.startswith("lenticular_core_")
            ]

            self.assertAlmostEqual(
                max(sizes), full_size, delta=full_size * 0.04, msg=name
            )

    def test_clouds_are_as_flat_as_the_original_and_base_is_lowest(self):
        for name in STEMS:
            heights = {
                row[0].split("_")[1]: float(row[2])
                for row in parse_obj_emitters(read(name, "obj"))
            }
            _, _, emitters = build(name)
            longest_m = max(
                max(abs(center_u) + half_u, abs(center_v) + half_v)
                for _, _, center_u, center_v, half_u, half_v in emitters
            )

            self.assertEqual(heights["base"], min(heights.values()))
            self.assertEqual(heights["crown"], max(heights.values()))
            self.assertLessEqual(max(heights.values()), 0.0)
            thickness_m = max(heights.values()) - min(heights.values())
            self.assertLess(thickness_m * 10.0, longest_m, name)


if __name__ == "__main__":
    unittest.main()
