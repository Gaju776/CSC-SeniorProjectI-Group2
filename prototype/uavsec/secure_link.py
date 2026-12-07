"""Secure link endpoint used by both proxies (Sections 6 and 7 of DESIGN.md).

One SecureEndpoint per proxy. It keeps, for each peer:
  R1 key, R2 send record (next_counter, reserved_until), R3 receive record
  (highest, window, restart_floor). reserved_until and restart_floor are saved in
  a counters file in blocks of B so a restart never reuses or re-accepts a counter.
"""
import json
import os
import struct
import threading
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

from . import mavlink_frame as mf

B = 256                 # counters per reserved block
W = 64                  # replay window
FLAG_PROTECTED = 0x02
RESYNC_MSGID = 0xFFF0   # internal message sent by a proxy after it starts
COUNTER_LEN = 4


class CounterStore:
    """counters.json: {"reserved_until": {peer: n}, "restart_floor": {peer: n}}.
    Written atomically (temp file, flush, fsync, rename)."""

    def __init__(self, path):
        self.path = path
        self.writes = 0
        self.data = {"reserved_until": {}, "restart_floor": {}}
        if os.path.exists(path):
            with open(path) as f:
                self.data = json.load(f)

    def get(self, field, peer):
        return self.data[field].get(str(peer), 0)

    def save(self, field, peer, value):
        new = {k: dict(v) for k, v in self.data.items()}
        new[field][str(peer)] = value
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(new, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)
        self.data = new
        self.writes += 1


def block_end(c):
    return -(-c // B) * B


class SecureEndpoint:
    def __init__(self, sysid, compid, keys, state_dir):
        """keys: {peer_sysid: 32-byte key}. state_dir holds counters.json and events.log."""
        os.makedirs(state_dir, exist_ok=True)
        self.sysid, self.compid = sysid, compid
        self.aead = {p: ChaCha20Poly1305(k) for p, k in keys.items()}
        self.store = CounterStore(os.path.join(state_dir, "counters.json"))
        self.log_path = os.path.join(state_dir, "events.log")
        self.lock = threading.Lock()
        self.send, self.recv = {}, {}
        for p in keys:                                   # on_start (Section 7.1)
            reserved = self.store.get("reserved_until", p)
            floor = self.store.get("restart_floor", p)
            self.send[p] = {"next": reserved + 1, "reserved": reserved}
            self.recv[p] = {"highest": floor, "window": (1 << W) - 1, "floor": floor}
        self.sent_counters = []                          # evidence: every counter this endpoint used

    # ---------------- helpers ----------------
    @staticmethod
    def _nonce(sysid, compid, c):
        return bytes([sysid, compid]) + bytes(6) + c.to_bytes(4, "little")

    def _log(self, peer, counter, reason):
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} peer={peer} counter={counter} {reason}\n"
        with open(self.log_path, "a") as f:
            f.write(line)

    # ---------------- sending side ----------------
    def protect(self, peer, msgid, payload, seq=0):
        if peer not in self.aead:
            self._log(peer, "-", "UNKNOWN_DRONE")
            raise KeyError("UNKNOWN_DRONE")
        with self.lock:
            s = self.send[peer]
            c = s["next"]
            if c > s["reserved"]:
                new_limit = s["reserved"] + B
                self.store.save("reserved_until", peer, new_limit)   # raises -> nothing sent
                s["reserved"] = new_limit
            s["next"] = c + 1
            self.sent_counters.append((peer, c))
        header = mf.build_header(len(payload), seq, self.sysid, self.compid, msgid, incompat=FLAG_PROTECTED)
        sealed = self.aead[peer].encrypt(self._nonce(self.sysid, self.compid, c), payload, header)
        body = header + c.to_bytes(COUNTER_LEN, "little") + sealed
        return body + struct.pack("<H", mf.x25_crc(body[1:]))

    def resync_frames(self):
        """Sent once after startup: tells each peer our saved restart floor."""
        return [(p, self.protect(p, RESYNC_MSGID, struct.pack("<I", self.recv[p]["floor"])))
                for p in self.aead]

    # ---------------- receiving side ----------------
    def _replay_ok(self, r, c):
        if c > r["highest"]:
            return True
        if c <= r["highest"] - W:
            return False
        return not (r["window"] >> (r["highest"] - c)) & 1

    def _record(self, r, c):
        if c > r["highest"]:
            r["window"] = ((r["window"] << (c - r["highest"])) | 1) & ((1 << W) - 1)
            r["highest"] = c
        else:
            r["window"] |= 1 << (r["highest"] - c)

    def accept(self, frame):
        """Returns (ok, reason, sender_sysid, msgid, payload, seq)."""
        try:
            h = mf.parse_header(frame)
        except ValueError:
            self._log("-", "-", "MALFORMED")
            return False, "MALFORMED", None, None, None, None
        if not h["incompat"] & FLAG_PROTECTED:
            self._log(h["sysid"], "-", "NOT_PROTECTED")
            return False, "NOT_PROTECTED", h["sysid"], None, None, None
        peer = h["sysid"]
        if peer not in self.aead or len(frame) < mf.HEADER_LEN + COUNTER_LEN + 16 + 2:
            self._log(peer, "-", "UNKNOWN_SENDER")
            return False, "UNKNOWN_SENDER", peer, None, None, None
        c = int.from_bytes(frame[mf.HEADER_LEN:mf.HEADER_LEN + COUNTER_LEN], "little")
        sealed = frame[mf.HEADER_LEN + COUNTER_LEN:-2]
        with self.lock:                                   # check and record together (Section 7.5)
            r = self.recv[peer]
            if not self._replay_ok(r, c):
                self._log(peer, c, "REPLAYED")
                return False, "REPLAYED", peer, h["msgid"], None, None
            try:
                plain = self.aead[peer].decrypt(self._nonce(h["sysid"], h["compid"], c), sealed, frame[:mf.HEADER_LEN])
            except InvalidTag:
                self._log(peer, c, "AUTH_FAILED")
                return False, "AUTH_FAILED", peer, h["msgid"], None, None
            if block_end(c) > r["floor"]:
                self.store.save("restart_floor", peer, block_end(c))
                r["floor"] = block_end(c)
            self._record(r, c)
        if h["msgid"] == RESYNC_MSGID:
            floor = struct.unpack("<I", plain)[0]
            with self.lock:
                s = self.send[peer]
                s["next"] = max(s["next"], floor + 1)
            return True, "RESYNC", peer, h["msgid"], plain, h["seq"]
        return True, "ok", peer, h["msgid"], plain, h["seq"]
