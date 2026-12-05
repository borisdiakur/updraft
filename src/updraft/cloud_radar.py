"""X-Plane RADR weather-radar sampling: where cloud actually sits.

`XPLMGetWeatherAtLocation` describes the weather region - cloud type,
coverage, base and top - but returns the same picture across a wide
area, so it cannot say which patch of sky holds a cloud. X-Plane's RADR
UDP output reports a grid of cloud cover, base, top and precipitation
around the aircraft, which is the missing spatial information.

The grid is coarse and arrives a slice at a time, so this keeps a
rolling cache and drops a cell once it is stale or far behind, leaving
only cloud recently seen near the glider.
"""
import math
import socket
import struct
import time

from .constants import (
    CLOUD_RADAR_CACHE_MAX_AGE_SECONDS,
    CLOUD_RADAR_BUCKET_DEGREES,
    CLOUD_RADAR_KEY_DECIMALS,
    CLOUD_RADAR_MAINTENANCE_INTERVAL_SECONDS,
    CLOUD_RADAR_MAX_CELLS,
    CLOUD_RADAR_MAX_POINTS_PER_TICK,
    CLOUD_RADAR_MERGE_DISTANCE_M,
    CLOUD_RADAR_MAX_SAMPLE_DISTANCE_M,
    CLOUD_RADAR_SAMPLE_NEAREST,
    CLOUD_RADAR_SAMPLE_WEIGHT_FLOOR_M,
    CLOUD_RADAR_SPACING_SAMPLES,
    CLOUD_RADAR_MERGE_DISTANCE_MAX_M,
    CLOUD_RADAR_MERGE_DISTANCE_MIN_M,
    CLOUD_RADAR_MERGE_SPACING_FRACTION,
    CLOUD_RADAR_REQUEST_POINTS,
    CLOUD_RADAR_REQUEST_RETRY_SECONDS,
    CLOUD_RADAR_TRIM_SLACK_CELLS,
    CLOUD_RADAR_RETENTION_M,
    CLOUD_RADAR_XPLANE_HOST,
    CLOUD_RADAR_XPLANE_PORT,
    METERS_PER_DEGREE_LATITUDE,
)

RADR_RECORD_BYTES = 24
RADR_HEADER_BYTES = 5


class CloudRadar:
    def __init__(self):
        self.socket = None
        self.available = False
        self.message = "Cloud radar not started."
        self.cells = {}
        self.radar_requested = False
        self.seconds_since_reply = 0.0
        self.packets_received = 0
        self.points_received = 0
        self.invalid_packets = 0
        self.points_dropped = 0
        self.last_reply_time = None
        self.observed_spacing_m = None
        self.observed_radius_m = 0.0
        self.expiry_detail = "no expiry yet"
        self.listen_port = None
        self.latitude = None
        self.longitude = None
        self.revision = 0
        self._buckets = {}
        self._maintenance_seconds = 0.0

    # Lifecycle ----------------------------------------------------------

    def start(self):
        if self.socket is not None:
            return

        try:
            self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            # Port 0: X-Plane replies to the sender, so an ephemeral port
            # avoids clashing with anything else listening on 49001. No
            # SO_REUSEADDR: on an ephemeral port it buys nothing and can
            # let a stale socket take the replies meant for this one.
            self.socket.bind(("127.0.0.1", 0))
            self.socket.setblocking(False)
            self.listen_port = self.socket.getsockname()[1]
            self.message = (
                f"Cloud radar listening on port {self.listen_port}; "
                "waiting for RADR data."
            )
            print(f"[Updraft] {self.message}")
        except Exception as error:
            self.stop()
            self.message = (
                f"Cloud radar could not open a socket: "
                f"{type(error).__name__}: {error}"
            )
            print(f"[Updraft] {self.message}")

    def stop(self):
        if self.socket is not None:
            try:
                self.socket.sendto(
                    struct.pack("<4sx10s", b"RADR", b"0"),
                    (CLOUD_RADAR_XPLANE_HOST, CLOUD_RADAR_XPLANE_PORT),
                )
            except OSError:
                pass

            try:
                self.socket.close()
            except OSError:
                pass

            self.socket = None

        self.available = False
        self.cells = {}
        self._buckets = {}
        self.radar_requested = False
        self.listen_port = None
        self.message = "Cloud radar stopped."

    # Sampling -----------------------------------------------------------

    def update(self, latitude, longitude, elapsed_seconds):
        if self.socket is None:
            return

        self.latitude = latitude
        self.longitude = longitude

        # RADR streams on its own once asked. Re-asking every second did
        # not throttle it and only reaffirmed the rate, so ask once and
        # again only if the stream has gone quiet.
        if not self.radar_requested:
            self._request_points()
            self.radar_requested = True

        before = self.packets_received
        self._receive_points()

        if self.packets_received > before:
            self.seconds_since_reply = 0.0
        else:
            self.seconds_since_reply += max(0.0, elapsed_seconds)

            if self.seconds_since_reply >= CLOUD_RADAR_REQUEST_RETRY_SECONDS:
                self.seconds_since_reply = 0.0
                self.radar_requested = False

        self._maintenance_seconds += max(0.0, elapsed_seconds)

        # Expiry and grid measurement walk every cell, so they run as
        # housekeeping rather than on every flight-loop tick.
        if (
            self._maintenance_seconds
            >= CLOUD_RADAR_MAINTENANCE_INTERVAL_SECONDS
        ):
            self._maintenance_seconds = 0.0
            self._expire_cells(latitude, longitude)
            self._measure_grid(latitude, longitude)

        self.available = bool(self.cells)

        if not self.packets_received:
            self.message = (
                "Cloud radar: no RADR replies yet. X-Plane must have its "
                "UDP data output reachable on port "
                f"{CLOUD_RADAR_XPLANE_PORT}."
            )
            return

        spacing = (
            f"{self.observed_spacing_m:.0f} m"
            if self.observed_spacing_m
            else "unknown"
        )
        self.message = (
            f"Cloud radar: {len(self.cells)} cells cached; "
            f"{self.points_received} points in "
            f"{self.packets_received} packets; "
            f"{self.invalid_packets} invalid; grid {spacing}; "
            f"reach {self.observed_radius_m / 1000.0:.1f} km; "
            f"{self.points_dropped} over budget; "
            f"last reply {self._age_text(self.last_reply_time)}. "
            f"At {self.latitude:.3f},{self.longitude:.3f}: "
            f"{self.expiry_detail}."
        )

    def _request_points(self):
        try:
            self.socket.sendto(
                struct.pack(
                    "<4sx10s",
                    b"RADR",
                    str(CLOUD_RADAR_REQUEST_POINTS).encode("ascii"),
                ),
                (CLOUD_RADAR_XPLANE_HOST, CLOUD_RADAR_XPLANE_PORT),
            )
        except OSError as error:
            self.radar_requested = False
            self.message = (
                f"Cloud radar request failed: "
                f"{type(error).__name__}: {error}"
            )

    def _receive_points(self):
        now = time.monotonic()
        parsed = 0

        while True:
            try:
                packet, _ = self.socket.recvfrom(65535)
            except BlockingIOError:
                return
            except OSError as error:
                self.message = (
                    f"Cloud radar receive failed: "
                    f"{type(error).__name__}: {error}"
                )
                return

            self.packets_received += 1
            self.last_reply_time = now

            if len(packet) < RADR_HEADER_BYTES or packet[:4] != b"RADR":
                self.invalid_packets += 1
                continue

            payload = packet[RADR_HEADER_BYTES:]

            if len(payload) % RADR_RECORD_BYTES != 0:
                self.invalid_packets += 1
                continue

            for offset in range(0, len(payload), RADR_RECORD_BYTES):
                if parsed >= CLOUD_RADAR_MAX_POINTS_PER_TICK:
                    self.points_dropped += 1
                    continue

                self._store_point(payload, offset, now)
                parsed += 1

    def _store_point(self, payload, offset, now):
        try:
            (
                longitude,
                latitude,
                base_msl_m,
                top_msl_m,
                cloud_ratio,
                precipitation_ratio,
            ) = struct.unpack_from("<ffffff", payload, offset)
        except struct.error:
            self.invalid_packets += 1
            return

        if not (
            -90.0 <= latitude <= 90.0
            and -180.0 <= longitude <= 180.0
        ):
            self.invalid_packets += 1
            return

        self.points_received += 1
        existing = self._nearest_within(
            latitude,
            longitude,
            self._merge_distance_m(),
        )

        if existing is not None:
            existing.update(
                {
                    "base_msl_m": base_msl_m,
                    "top_msl_m": top_msl_m,
                    "cloud_ratio": max(0.0, min(1.0, cloud_ratio)),
                    "precipitation_ratio": max(
                        0.0,
                        min(1.0, precipitation_ratio),
                    ),
                    "time": now,
                }
            )
            self.revision += 1
            return

        key = self._grid_key(latitude, longitude)
        cell = {
            "key": key,
            "latitude": latitude,
            "longitude": longitude,
            "base_msl_m": base_msl_m,
            "top_msl_m": top_msl_m,
            "cloud_ratio": max(0.0, min(1.0, cloud_ratio)),
            "precipitation_ratio": max(0.0, min(1.0, precipitation_ratio)),
            "time": now,
        }
        self.cells[key] = cell
        self._buckets.setdefault(
            self._bucket_key(latitude, longitude),
            [],
        ).append(cell)
        self.revision += 1

        if len(self.cells) > CLOUD_RADAR_MAX_CELLS + CLOUD_RADAR_TRIM_SLACK_CELLS:
            self._trim_to_cell_limit()

    def _trim_to_cell_limit(self):
        """Hold the cache to its cap as points arrive.

        Enforcing it only in the once-a-second housekeeping let a fast
        stream run the cache far past the cap and back again, which is
        what made the cached-cell count sawtooth and the overlay blink.
        """
        if self.latitude is None or self.longitude is None:
            return

        closest = sorted(
            self.cells.values(),
            key=lambda cell: self.distance_m(
                self.latitude,
                self.longitude,
                cell["latitude"],
                cell["longitude"],
            ),
        )[:CLOUD_RADAR_MAX_CELLS]

        self.cells = {cell["key"]: cell for cell in closest}
        self._reindex()

    def _merge_distance_m(self):
        if not self.observed_spacing_m:
            return CLOUD_RADAR_MERGE_DISTANCE_M

        return min(
            CLOUD_RADAR_MERGE_DISTANCE_MAX_M,
            max(
                CLOUD_RADAR_MERGE_DISTANCE_MIN_M,
                self.observed_spacing_m * CLOUD_RADAR_MERGE_SPACING_FRACTION,
            ),
        )

    def _grid_key(self, latitude, longitude):
        """Key a cell on where it actually is, not on a guessed grid.

        Quantising to an assumed cell size aliases X-Plane's real grid
        whenever the two do not divide evenly, which draws one grid of
        cloud cells as two interleaved ones. Rounding to about 10 m only
        collapses repeat reports of the same point.
        """
        return (
            round(latitude, CLOUD_RADAR_KEY_DECIMALS),
            round(longitude, CLOUD_RADAR_KEY_DECIMALS),
        )

    def _bucket_key(self, latitude, longitude):
        return (
            int(math.floor(latitude / CLOUD_RADAR_BUCKET_DEGREES)),
            int(math.floor(longitude / CLOUD_RADAR_BUCKET_DEGREES)),
        )

    def _nearby_cells(self, latitude, longitude):
        """Cells around a point, searching outward only as far as needed.

        Scanning a fixed block still touched most of a dense cache, so
        rings are added until enough cells are in hand. A coarse radar
        grid then reaches far enough to find its neighbours, while a fine
        one stops at the first ring.
        """
        bucket_x, bucket_y = self._bucket_key(latitude, longitude)
        found = []

        for ring in range(self._maximum_ring() + 1):
            for offset_x in range(-ring, ring + 1):
                for offset_y in range(-ring, ring + 1):
                    if max(abs(offset_x), abs(offset_y)) != ring:
                        continue

                    bucket = self._buckets.get(
                        (bucket_x + offset_x, bucket_y + offset_y)
                    )

                    if bucket:
                        found.extend(bucket)

            if len(found) >= CLOUD_RADAR_SAMPLE_NEAREST:
                return found

        return found

    def _maximum_ring(self):
        bucket_m = CLOUD_RADAR_BUCKET_DEGREES * METERS_PER_DEGREE_LATITUDE
        return max(
            1,
            int(math.ceil(CLOUD_RADAR_MAX_SAMPLE_DISTANCE_M / bucket_m)),
        )

    def _nearest_within(self, latitude, longitude, limit_m):
        nearest = None
        nearest_m = limit_m

        for cell in self._nearby_cells(latitude, longitude):
            distance_m = self.distance_m(
                latitude,
                longitude,
                cell["latitude"],
                cell["longitude"],
            )

            if distance_m <= nearest_m:
                nearest = cell
                nearest_m = distance_m

        return nearest

    def _reindex(self):
        self._buckets = {}

        for cell in self.cells.values():
            self._buckets.setdefault(
                self._bucket_key(cell["latitude"], cell["longitude"]),
                [],
            ).append(cell)

    def _expire_cells(self, latitude, longitude):
        """Drop cells that are stale, far behind, or over the cap."""
        now = time.monotonic()
        before = len(self.cells)

        # A position of (0, 0) means the aircraft datarefs have not been
        # read yet. Culling by distance against it would put every real
        # cell thousands of kilometres away and empty the cache.
        position_known = (
            abs(latitude) > 0.001 or abs(longitude) > 0.001
        )
        aged = distant = 0
        retained = {}

        for key, cell in self.cells.items():
            if now - cell["time"] > CLOUD_RADAR_CACHE_MAX_AGE_SECONDS:
                aged += 1
                continue

            if position_known and self.distance_m(
                latitude,
                longitude,
                cell["latitude"],
                cell["longitude"],
            ) > CLOUD_RADAR_RETENTION_M:
                distant += 1
                continue

            retained[key] = cell

        trimmed = 0

        if len(retained) > CLOUD_RADAR_MAX_CELLS:
            # Keep the closest, not the newest. The newest cells are
            # whichever wedge the scan just swept, which can be nowhere
            # near the glider.
            closest = sorted(
                retained.values(),
                key=lambda cell: self.distance_m(
                    latitude,
                    longitude,
                    cell["latitude"],
                    cell["longitude"],
                ),
            )[:CLOUD_RADAR_MAX_CELLS]
            trimmed = len(retained) - len(closest)
            retained = {cell["key"]: cell for cell in closest}

        self.expiry_detail = (
            f"kept {len(retained)}/{before}; dropped {aged} aged, "
            f"{distant} beyond {CLOUD_RADAR_RETENTION_M / 1000.0:.0f} km, "
            f"{trimmed} over cap"
            + ("" if position_known else "; POSITION UNKNOWN")
        )

        if len(retained) != before:
            self.revision += 1

        self.cells = retained
        self._reindex()

    def _measure_grid(self, latitude, longitude):
        """Grid pitch as the median distance to a neighbouring cell.

        The smallest gap between rows collapsed to a few metres as soon
        as the scan pattern was rotated or the coordinates carried
        float32 jitter, which sized the cloud overlay sub-pixel and made
        it vanish. A median nearest-neighbour distance does not care how
        the grid is oriented.
        """
        cells = list(self.cells.values())

        if len(cells) < 2:
            return

        step = max(1, len(cells) // CLOUD_RADAR_SPACING_SAMPLES)
        separations = []

        for cell in cells[::step]:
            nearest_m = None

            for other in self._nearby_cells(
                cell["latitude"],
                cell["longitude"],
            ):
                if other is cell:
                    continue

                distance_m = self.distance_m(
                    cell["latitude"],
                    cell["longitude"],
                    other["latitude"],
                    other["longitude"],
                )

                if distance_m > 0.0 and (
                    nearest_m is None or distance_m < nearest_m
                ):
                    nearest_m = distance_m

            if nearest_m is not None:
                separations.append(nearest_m)

        if separations:
            separations.sort()
            self.observed_spacing_m = separations[len(separations) // 2]

        self.observed_radius_m = max(
            self.distance_m(
                latitude,
                longitude,
                cell["latitude"],
                cell["longitude"],
            )
            for cell in cells
        )

    # Queries ------------------------------------------------------------

    def fresh_cells(self):
        return list(self.cells.values())

    def sample_at(self, latitude, longitude):
        """Blend the nearest cells into a cloud reading for one point.

        The radar grid is far coarser than a thermal, so anything keyed
        to a cell lands on a 1.8 km lattice. Interpolating instead gives
        a continuous field that can be asked about any position, which is
        what placement needs.
        """
        nearby = []

        for cell in self._nearby_cells(latitude, longitude):
            distance_m = self.distance_m(
                latitude,
                longitude,
                cell["latitude"],
                cell["longitude"],
            )

            if distance_m <= CLOUD_RADAR_MAX_SAMPLE_DISTANCE_M:
                nearby.append((distance_m, cell))

        if not nearby:
            return None

        nearby.sort(key=lambda entry: entry[0])
        now = time.monotonic()
        cover = base = top = precipitation = weight_total = 0.0

        for distance_m, cell in nearby[:CLOUD_RADAR_SAMPLE_NEAREST]:
            age_weight = max(
                0.15,
                1.0
                - (now - cell["time"]) / CLOUD_RADAR_CACHE_MAX_AGE_SECONDS,
            )
            # Inverse square, not inverse distance: a small cloud is a
            # low cover value in one cell surrounded by clear ones, and
            # gentler weighting averaged it away into no cloud at all.
            span_m = max(CLOUD_RADAR_SAMPLE_WEIGHT_FLOOR_M, distance_m)
            weight = age_weight / (span_m * span_m)
            cover += cell["cloud_ratio"] * weight
            base += cell["base_msl_m"] * weight
            top += cell["top_msl_m"] * weight
            precipitation += cell["precipitation_ratio"] * weight
            weight_total += weight

        if weight_total <= 0.0:
            return None

        return {
            "cloud_ratio": cover / weight_total,
            "base_msl_m": base / weight_total,
            "top_msl_m": top / weight_total,
            "precipitation_ratio": precipitation / weight_total,
        }

    def cloud_above(self, latitude, longitude, altitude_msl_m):
        """Height of cloud base above the aircraft, as the probe reports it."""
        sample = self.sample_at(latitude, longitude)

        if sample is None or sample["cloud_ratio"] <= 0.0:
            return None

        above_m = sample["base_msl_m"] - altitude_msl_m

        return above_m if above_m > 0.0 else None

    def relative_cells(self, max_range_m=None):
        """Cached cells as offsets from the glider, for the debug map.

        Cells are already dropped once stale or far behind, so whatever
        this returns is cloud recently seen nearby. The age rides along
        so the display can fade a sample rather than imply it is current.
        """
        if self.latitude is None:
            return []

        now = time.monotonic()
        cosine = math.cos(math.radians(self.latitude))
        limit_m = float("inf") if max_range_m is None else max_range_m
        visible = []

        for cell in self.cells.values():
            east_m = (
                (cell["longitude"] - self.longitude)
                * METERS_PER_DEGREE_LATITUDE
                * cosine
            )
            north_m = (
                (cell["latitude"] - self.latitude)
                * METERS_PER_DEGREE_LATITUDE
            )

            # Cheap rejection before any projection work: the panel only
            # ever shows a few kilometres, while the cache reaches twelve.
            if abs(east_m) > limit_m or abs(north_m) > limit_m:
                continue

            visible.append(
                {
                    "east_m": east_m,
                    "north_m": north_m,
                    "cloud_ratio": cell["cloud_ratio"],
                    "precipitation_ratio": cell["precipitation_ratio"],
                    "age_fraction": min(
                        1.0,
                        (now - cell["time"])
                        / CLOUD_RADAR_CACHE_MAX_AGE_SECONDS,
                    ),
                }
            )

        return visible

    def distance_m(self, latitude_a, longitude_a, latitude_b, longitude_b):
        north_m = (latitude_b - latitude_a) * METERS_PER_DEGREE_LATITUDE
        east_m = (
            (longitude_b - longitude_a)
            * METERS_PER_DEGREE_LATITUDE
            * math.cos(math.radians(latitude_a))
        )
        return math.hypot(north_m, east_m)

    def _age_text(self, timestamp):
        if timestamp is None:
            return "never"

        return f"{time.monotonic() - timestamp:.0f} s ago"
