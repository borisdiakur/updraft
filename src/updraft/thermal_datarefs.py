"""Read-only datarefs that publish Updraft's active thermals to other plugins.

Contract version 1. Every array has MAX_THERMALS slots; only the first
`updraft/thermals/count` slots are valid. Slots are ordered nearest to the
aircraft first and can reorder as thermals come and go, so follow a thermal
by its `id`, not by its slot.

    updraft/thermals/version                     int
    updraft/thermals/count                       int, 0..8
    updraft/thermals/id                          int[8]   stable per thermal
    updraft/thermals/lat                         float[8] ground position, deg
    updraft/thermals/lon                         float[8] ground position, deg
    updraft/thermals/ground_msl_m                float[8] terrain elevation
    updraft/thermals/top_agl_m                   float[8] top of soarable lift
    updraft/thermals/core_radius_m               float[8] radius at the ground
    updraft/thermals/core_radius_top_m           float[8] radius at top_agl_m
    updraft/thermals/strength                    float[8] 0..1, 0 = no lift now
    updraft/thermals/core_lift_mps               float[8] see below
    updraft/thermals/drift_e_m                   float[8] eastward drift at top
    updraft/thermals/drift_n_m                   float[8] northward drift at top
    updraft/thermals/drift_full_height_agl_m     float[8] see below

core_lift_mps is the speed of the rising air at the centre of the core, at
the user aircraft's current height, as the glider feels it. It is the air's
speed, before the glider's own sink, so it is not the glider's vario. It
follows the user's thermal strength setting and is 0 whenever strength is.

The thermal leans downwind. At height h above ground its centre is the
ground position plus (drift_e_m, drift_n_m) * min(1, h /
drift_full_height_agl_m). Its core radius grows linearly from
core_radius_m at the ground to core_radius_top_m at top_agl_m.
"""
import hashlib

from XPPython3 import xp

from .thermal_map import thermal_intensity

DATAREF_PREFIX = "updraft/thermals/"
CONTRACT_VERSION = 1
MAX_THERMALS = 8

FLOAT_ARRAYS = (
    "core_lift_mps",
    "lat",
    "lon",
    "ground_msl_m",
    "top_agl_m",
    "core_radius_m",
    "core_radius_top_m",
    "strength",
    "drift_e_m",
    "drift_n_m",
    "drift_full_height_agl_m",
)


def stable_id(key):
    """Positive 31-bit integer that identifies a thermal across updates."""
    digest = hashlib.sha256(f"updraft-thermal-id-v1:{key}".encode()).digest()
    return int.from_bytes(digest[:4], "big") & 0x7FFFFFFF


class ThermalDatarefs:
    def __init__(self):
        self.accessors = []
        self.count = 0
        self.ids = [0] * MAX_THERMALS
        self.floats = {
            name: [0.0] * MAX_THERMALS for name in FLOAT_ARRAYS
        }

    def register(self):
        if self.accessors:
            return

        def add(name, **callbacks):
            self.accessors.append(
                xp.registerDataAccessor(
                    DATAREF_PREFIX + name,
                    writable=0,
                    **callbacks,
                )
            )

        add("version", readInt=lambda refcon: CONTRACT_VERSION)
        add("count", readInt=lambda refcon: self.count)
        add("id", readIntArray=self._read_ids)

        for name in FLOAT_ARRAYS:
            add(
                name,
                readFloatArray=self._read_floats,
                readRefCon=name,
            )

    def unregister(self):
        for accessor in self.accessors:
            xp.unregisterDataAccessor(accessor)

        self.accessors = []

    def clear(self):
        self.count = 0
        self.ids = [0] * MAX_THERMALS
        self.floats = {
            name: [0.0] * MAX_THERMALS for name in FLOAT_ARRAYS
        }

    def publish(self, thermal_map, weather, settings):
        if not (settings.master_enabled and settings.thermals_enabled):
            self.clear()
            return

        candidates = sorted(
            thermal_map.candidates,
            key=lambda candidate: candidate["distance_m"],
        )[:MAX_THERMALS]
        ids = [0] * MAX_THERMALS
        floats = {name: [0.0] * MAX_THERMALS for name in FLOAT_ARRAYS}

        for slot, candidate in enumerate(candidates):
            profile = thermal_map.soaring_profile(candidate, weather)
            strength = 0.0
            core_lift_mps = 0.0

            if candidate.get("status") == "Eligible":
                core_lift_mps = (
                    settings.thermal_strength_mps
                    * thermal_intensity(candidate)
                )
                strength = max(
                    0.0,
                    min(
                        1.0,
                        candidate["lifecycle_factor"]
                        * candidate.get("environment_factor", 1.0)
                        * candidate.get("fade_factor", 1.0),
                    ),
                )

            ids[slot] = stable_id(candidate["key"])
            floats["lat"][slot] = candidate["base_latitude"]
            floats["lon"][slot] = candidate["base_longitude"]
            floats["ground_msl_m"][slot] = profile["ground_msl_m"]
            floats["top_agl_m"][slot] = profile["top_agl_m"]
            floats["core_radius_m"][slot] = profile["core_radius_m"]
            floats["core_radius_top_m"][slot] = profile[
                "core_radius_top_m"
            ]
            floats["strength"][slot] = strength
            floats["core_lift_mps"][slot] = core_lift_mps
            floats["drift_e_m"][slot] = profile["drift_east_m"]
            floats["drift_n_m"][slot] = profile["drift_north_m"]
            floats["drift_full_height_agl_m"][slot] = profile[
                "drift_full_height_agl_m"
            ]

        self.count = len(candidates)
        self.ids = ids
        self.floats = floats

    def _read_ids(self, refcon, values, offset, count):
        return self._copy(self.ids, values, offset, count)

    def _read_floats(self, refcon, values, offset, count):
        return self._copy(self.floats[refcon], values, offset, count)

    def _copy(self, data, values, offset, count):
        if values is None:
            return len(data)

        chunk = data[offset:offset + count]
        values.extend(chunk)

        return len(chunk)
