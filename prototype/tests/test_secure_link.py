"""Unit tests for the secure link endpoint. Run with:  python -m unittest discover -s tests"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from uavsec import mavlink_frame as mf
from uavsec.secure_link import B, SecureEndpoint

KEY1, KEY2 = bytes(range(32)), bytes(range(32, 64))
GCS, DRONE = 255, 1


class SecureLinkTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.gcs = SecureEndpoint(GCS, 190, {DRONE: KEY1}, os.path.join(self.dir, "gcs"))
        self.drone = self.new_drone()

    def tearDown(self):
        shutil.rmtree(self.dir)

    def new_drone(self, key=KEY1):
        return SecureEndpoint(DRONE, 1, {GCS: key}, os.path.join(self.dir, "drone"))

    def command(self):
        return self.gcs.protect(DRONE, mf.MSG_ID["COMMAND_LONG"], mf.payload_command_long(20, DRONE))

    def test_valid_command_accepted(self):                     # F2
        ok, reason, sender, msgid, plain, _ = self.drone.accept(self.command())
        self.assertTrue(ok)
        self.assertEqual(plain, mf.payload_command_long(20, DRONE))

    def test_replay_rejected(self):                            # C2
        frame = self.command()
        self.assertTrue(self.drone.accept(frame)[0])
        self.assertEqual(self.drone.accept(frame)[1], "REPLAYED")

    def test_altered_frame_rejected(self):                     # C1
        frame = bytearray(self.command())
        frame[20] ^= 1
        self.assertEqual(self.drone.accept(bytes(frame))[1], "AUTH_FAILED")

    def test_wrong_key_rejected(self):                         # C1, F4
        other = self.new_drone(KEY2)
        self.assertEqual(other.accept(self.command())[1], "AUTH_FAILED")

    def test_late_packet_inside_window_accepted(self):
        a, b = self.command(), self.command()
        self.assertTrue(self.drone.accept(b)[0])
        self.assertTrue(self.drone.accept(a)[0])

    def test_replay_after_restart_rejected(self):              # C2, rule D4/D5, scenario S2
        frame = self.command()
        self.assertTrue(self.drone.accept(frame)[0])
        restarted = self.new_drone()
        self.assertEqual(restarted.accept(frame)[1], "REPLAYED")

    def test_no_counter_reuse_after_restart(self):             # rule D3
        for _ in range(3):
            self.gcs.protect(DRONE, 0, bytes(9))
        before = {c for _, c in self.gcs.sent_counters}
        restarted = SecureEndpoint(GCS, 190, {DRONE: KEY1}, os.path.join(self.dir, "gcs"))
        restarted.protect(DRONE, 0, bytes(9))
        self.assertTrue(before.isdisjoint(c for _, c in restarted.sent_counters))

    def test_resync_moves_sender_past_floor(self):             # Section 7.4
        self.drone.accept(self.command())
        restarted = self.new_drone()
        for _, frame in restarted.resync_frames():
            self.assertEqual(self.gcs.accept(frame)[1], "RESYNC")
        ok, *_ = restarted.accept(self.command())
        self.assertTrue(ok)

    def test_counter_file_written_once_per_block(self):        # Section 6.2
        for _ in range(B):
            self.gcs.protect(DRONE, 0, bytes(9))
        self.assertEqual(self.gcs.store.writes, 1)


if __name__ == "__main__":
    unittest.main()
