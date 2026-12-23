"""Secure link endpoint used by both proxies (Sections 6 and 7 of DESIGN.md).

One SecureEndpoint per proxy. It keeps, for each peer:
  R1 key, R2 send record (next_counter, reserved_until), R3 receive record
  (highest, window, restart_floor). reserved_until and restart_floor are saved in
  a counters file in blocks of B so a restart never reuses or re-accepts a counter.

v0.3: the counters file is created at enrollment and records which key it belongs to.
A proxy refuses to start if the file is missing, damaged, or belongs to another key
(STARTUP_REFUSED), instead of starting from zero. The fix is to enroll a new key.
"""
import hashlib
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


class StartupRefused(Exception):
    """Raised when a proxy must not start: its saved counters cannot be trusted."""


class LinkError(Exception):
    """protect() could not send: UNKNOWN_DRONE, REVOKED or STORAGE_FAILED. Nothing was sent."""


def key_id(key):
    """Short fingerprint of a key, stored next to its counters (never the key itself)."""
    return hashlib.sha256(key).hexdigest()[:16]


def write_json_atomically(path, data, mode=None):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    if mode is not None:
        os.chmod(tmp, mode)
    os.replace(tmp, path)


class CounterStore:
    """counters.json: {"key_id": {peer: id}, "reserved_until": {peer: n}, "restart_floor": {peer: n}}.
    Created at enrollment. Written atomically (temp file, flush, fsync, rename)."""

    FIELDS = ("key_id", "reserved_until", "restart_floor")

    def __init__(self, path):
        self.path = path
        self.writes = 0
        if not os.path.exists(path):
            raise StartupRefused("COUNTER_FILE_MISSING")
        try:
            with open(path) as f:
                self.data = json.load(f)
            assert all(isinstance(self.data[k], dict) for k in self.FIELDS)
        except (ValueError, KeyError, AssertionError, OSError):
            raise StartupRefused("COUNTER_FILE_DAMAGED")

    def get(self, field, peer):
        return self.data[field].get(str(peer), 0)

    def save(self, field, peer, value):
        new = {k: dict(v) for k, v in self.data.items()}
        new[field][str(peer)] = value
        write_json_atomically(self.path, new)
        self.data = new
        self.writes += 1


def block_end(c):
    return -(-c // B) * B


def load_keys(state_dir):
    """keys.json written by enrollment. Returns ({peer: key} for active keys, {revoked peers})."""
    path = os.path.join(state_dir, "keys.json")
    if not os.path.exists(path):
        raise StartupRefused("KEY_FILE_MISSING")
    with open(path) as f:
        records = json.load(f)
    active = {int(p): bytes.fromhex(r["key"]) for p, r in records.items() if r["status"] == "active"}
    revoked = {int(p) for p, r in records.items() if r["status"] == "revoked"}
    return active, revoked


class SecureEndpoint:
    def __init__(self, sysid, compid, state_dir, keys=None, revoked=()):
        """Loads keys.json and counters.json from state_dir (both written by enrollment).
        Refuses to start (StartupRefused) if either is missing, damaged, or the counters belong
        to a different key. state_dir also holds events.log."""
        os.makedirs(state_dir, exist_ok=True)
        self.sysid, self.compid, self.state_dir = sysid, compid, state_dir
        self.log_path = os.path.join(state_dir, "events.log")
        self.lock = threading.Lock()
        self.sent_counters = []                          # evidence: every counter this endpoint used
        try:
            if keys is None:
                keys, revoked = load_keys(state_dir)
            self.store = CounterStore(os.path.join(state_dir, "counters.json"))
            for p, k in keys.items():
                if self.store.get("key_id", p) != key_id(k):
                    raise StartupRefused("COUNTER_FILE_WRONG_KEY")
        except StartupRefused as e:
            self._log("-", "-", f"STARTUP_REFUSED {e}")
            raise
        self.revoked = set(revoked)
        self.aead, self.send, self.recv = {}, {}, {}
        for p, k in keys.items():                        # on_start (Section 7.1)
            self._load_peer(p, k)

    def _load_peer(self, p, k):
        reserved = self.store.get("reserved_until", p)
        floor = self.store.get("restart_floor", p)
        self.aead[p] = ChaCha20Poly1305(k)
        self.send[p] = {"next": reserved + 1, "reserved": reserved}
        self.recv[p] = {"highest": floor, "window": (1 << W) - 1, "floor": floor}

    def reload_peer(self, peer):
        """After enrollment changed one peer's key (re-key or revoke), load it without a restart."""
        keys, revoked = load_keys(self.state_dir)
        with self.lock:
            self.store = CounterStore(self.store.path)
            self.revoked = revoked
            for d in (self.aead, self.send, self.recv):
                d.pop(peer, None)
            if peer in keys:
                if self.store.get("key_id", peer) != key_id(keys[peer]):
                    raise StartupRefused("COUNTER_FILE_WRONG_KEY")
                self._load_peer(peer, keys[peer])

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
        """Returns the protected frame, or raises LinkError (logged; nothing is sent)."""
        if peer not in self.aead:
            reason = "REVOKED" if peer in self.revoked else "UNKNOWN_DRONE"
            self._log(peer, "-", reason)
            raise LinkError(reason)
        with self.lock:
            s = self.send[peer]
            c = s["next"]
            if c > s["reserved"]:
                new_limit = s["reserved"] + B
                try:
                    self.store.save("reserved_until", peer, new_limit)
                except OSError:
                    self._log(peer, c, "STORAGE_FAILED")
                    raise LinkError("STORAGE_FAILED")       # never send with an unsaved counter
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
        if peer in self.revoked:
            self._log(peer, "-", "REVOKED")
            return False, "REVOKED", peer, None, None, None
        if peer not in self.aead:
            self._log(peer, "-", "UNKNOWN_SENDER")
            return False, "UNKNOWN_SENDER", peer, None, None, None
        if len(frame) < mf.HEADER_LEN + COUNTER_LEN + 16 + 2 or len(frame) != mf.HEADER_LEN + COUNTER_LEN + h["len"] + 16 + 2:
            self._log(peer, "-", "MALFORMED")
            return False, "MALFORMED", peer, None, None, None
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
                try:
                    self.store.save("restart_floor", peer, block_end(c))
                except OSError:
                    self._log(peer, c, "STORAGE_FAILED")
                    return False, "STORAGE_FAILED", peer, h["msgid"], None, None
                r["floor"] = block_end(c)
            self._record(r, c)
        if h["msgid"] == RESYNC_MSGID:
            floor = struct.unpack("<I", plain)[0]
            with self.lock:
                s = self.send[peer]
                s["next"] = max(s["next"], floor + 1)
            return True, "RESYNC", peer, h["msgid"], plain, h["seq"]
        return True, "ok", peer, h["msgid"], plain, h["seq"]
