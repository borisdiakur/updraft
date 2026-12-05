import struct
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from updraft.cloud_radar import CloudRadar
from updraft.constants import CLOUD_RADAR_CACHE_MAX_AGE_SECONDS


class DummySocket:
    def __init__(self, packets=None):
        self.packets = list(packets or [])
        self.sent = []

    def sendto(self, data, addr):
        self.sent.append((data, addr))

    def recvfrom(self, _bufsize):
        if not self.packets:
            raise BlockingIOError
        return self.packets.pop(0), ("127.0.0.1", 49000)

    def close(self):
        pass


def make_radr_packet(*records):
    payload = b"".join(
        struct.pack("<ffffff", lon, lat, base_m, top_m, cover, precip)
        for lon, lat, base_m, top_m, cover, precip in records
    )
    return b"RADR\x00" + payload


class TestCloudRadar(unittest.TestCase):
    def test_parses_valid_radr_packet_and_clamps_ratios(self):
        radar = CloudRadar()
        radar.socket = DummySocket(
            [
                make_radr_packet(
                    (11.0, 47.0, 1800.0, 2900.0, 1.4, -0.2),
                    (11.02, 47.0, 1900.0, 3100.0, 0.5, 0.1),
                )
            ]
        )

        radar.update(47.0, 11.0, 0.25)

        self.assertTrue(radar.available)
        self.assertEqual(radar.packets_received, 1)
        self.assertEqual(radar.points_received, 2)
        self.assertEqual(radar.invalid_packets, 0)
        self.assertEqual(len(radar.cells), 2)
        self.assertEqual(len(radar.socket.sent), 1)

        sample = radar.sample_at(47.0, 11.0)
        self.assertIsNotNone(sample)
        self.assertLessEqual(sample["cloud_ratio"], 1.0)
        self.assertGreaterEqual(sample["precipitation_ratio"], 0.0)

    def test_rejects_malformed_packets_safely(self):
        radar = CloudRadar()
        radar.socket = DummySocket(
            [
                b"BAD!",
                b"RADR\x00\x01\x02",
                make_radr_packet((200.0, 47.0, 1000.0, 2000.0, 0.5, 0.0)),
            ]
        )

        radar.update(47.0, 11.0, 0.25)

        self.assertEqual(radar.packets_received, 3)
        self.assertEqual(radar.invalid_packets, 3)
        self.assertEqual(radar.points_received, 0)
        self.assertFalse(radar.available)

    def test_merges_nearby_reports_into_existing_cell(self):
        radar = CloudRadar()
        radar.socket = DummySocket(
            [
                make_radr_packet((11.0, 47.0, 1500.0, 2500.0, 0.4, 0.0)),
                make_radr_packet((11.0005, 47.0005, 1600.0, 2700.0, 0.7, 0.0)),
            ]
        )

        radar.update(47.0, 11.0, 0.25)

        self.assertEqual(len(radar.cells), 1)
        cell = next(iter(radar.cells.values()))
        self.assertAlmostEqual(cell["cloud_ratio"], 0.7, places=5)
        self.assertAlmostEqual(cell["base_msl_m"], 1600.0, places=3)

    def test_cloud_above_and_relative_cells(self):
        radar = CloudRadar()
        radar.socket = DummySocket(
            [make_radr_packet((11.0, 47.0, 2000.0, 3000.0, 0.6, 0.0))]
        )
        radar.update(47.0, 11.0, 0.25)

        self.assertAlmostEqual(radar.cloud_above(47.0, 11.0, 1200.0), 800.0, places=2)
        self.assertIsNone(radar.cloud_above(47.0, 11.0, 2200.0))

        visible = radar.relative_cells(max_range_m=500.0)
        self.assertEqual(len(visible), 1)
        self.assertAlmostEqual(visible[0]["east_m"], 0.0, places=2)
        self.assertAlmostEqual(visible[0]["north_m"], 0.0, places=2)

    def test_expires_stale_and_distant_cells(self):
        radar = CloudRadar()
        radar.socket = DummySocket(
            [
                make_radr_packet(
                    (11.0, 47.0, 1800.0, 2800.0, 0.5, 0.0),
                    (11.5, 47.5, 1800.0, 2800.0, 0.5, 0.0),
                )
            ]
        )
        radar.update(47.0, 11.0, 1.5)
        self.assertEqual(len(radar.cells), 1)

        only_cell = next(iter(radar.cells.values()))
        only_cell["time"] = time.monotonic() - CLOUD_RADAR_CACHE_MAX_AGE_SECONDS - 5.0
        radar.update(47.0, 11.0, 1.5)
        self.assertEqual(len(radar.cells), 0)


if __name__ == "__main__":
    unittest.main()
