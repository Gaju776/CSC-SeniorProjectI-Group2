"""Unit tests for the secure link endpoint. Run with:  python -m unittest discover -s tests"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from uavsec import mavlink_frame as mf
from uavsec.enrollment import EnrollmentError, enroll, revoke
from uavsec.secure_link import B, LinkError, SecureEndpoint, StartupRefused

GCS, DRONE = 255, 1


class SecureLinkTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.gcs_dir, self.drone_dir = os.path.join(self.dir, "gcs"), os.path.join(self.dir, "drone")
        enroll(self.gcs_dir, self.drone_dir, DRONE)
        self.gcs = SecureEndpoint(GCS, 190, self.gcs_dir)
        self.drone = self.new_drone()

    def tearDown(self):
        shutil.rmtree(self.dir)

    def new_drone(self):
        return SecureEndpoint(DRONE, 1, self.drone_dir)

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
        other_dir = os.path.join(self.dir, "other")
        enroll(os.path.join(self.dir, "gcs2"), other_dir, DRONE)
        other = SecureEndpoint(DRONE, 1, other_dir)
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
        restarted = SecureEndpoint(GCS, 190, self.gcs_dir)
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

    # ---- v0.3: missing or wrong counter file, storage failure, enrollment, revocation ----
    def test_missing_counter_file_refuses_start(self):         # TS3 correction, rule D3
        os.remove(os.path.join(self.drone_dir, "counters.json"))
        with self.assertRaises(StartupRefused):
            self.new_drone()
        with open(os.path.join(self.drone_dir, "events.log")) as f:
            self.assertIn("STARTUP_REFUSED COUNTER_FILE_MISSING", f.read())

    def test_damaged_counter_file_refuses_start(self):
        with open(os.path.join(self.drone_dir, "counters.json"), "w") as f:
            f.write("{not json")
        with self.assertRaises(StartupRefused):
            self.new_drone()

    def test_counter_file_from_other_key_refuses_start(self):  # e.g. restored from an old backup
        enroll(os.path.join(self.dir, "gcs2"), os.path.join(self.dir, "d2"), DRONE)
        shutil.copy(os.path.join(self.dir, "d2", "counters.json"), os.path.join(self.drone_dir, "counters.json"))
        with self.assertRaises(StartupRefused):
            self.new_drone()

    def test_rekey_recovers_and_old_frames_fail(self):         # recovery after a lost counter file
        old = self.command()
        os.remove(os.path.join(self.drone_dir, "counters.json"))
        enroll(self.gcs_dir, self.drone_dir, DRONE, replace=True)
        self.gcs.reload_peer(DRONE)
        drone = self.new_drone()
        self.assertEqual(drone.accept(old)[1], "AUTH_FAILED")
        self.assertTrue(drone.accept(self.command())[0])

    def test_enrolling_same_id_twice_refused(self):            # rule D1
        with self.assertRaises(EnrollmentError):
            enroll(self.gcs_dir, self.drone_dir, DRONE)

    def test_storage_failure_sends_nothing(self):              # S3
        def fail(*a):
            raise OSError("disk full")
        self.gcs.store.save = fail
        with self.assertRaises(LinkError):
            self.command()
        self.assertEqual(self.gcs.sent_counters, [])

    def test_revoked_drone_rejected(self):                     # M3
        telemetry = self.drone.protect(GCS, 0, bytes(9))
        revoke(self.gcs_dir, DRONE)
        self.gcs.reload_peer(DRONE)
        self.assertEqual(self.gcs.accept(telemetry)[1], "REVOKED")
        with self.assertRaises(LinkError):
            self.command()


if __name__ == "__main__":
    unittest.main()
