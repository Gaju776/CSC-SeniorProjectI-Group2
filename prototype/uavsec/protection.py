"""Protection approaches compared in the feasibility experiment.

A  Plain         - unprotected MAVLink 2 (baseline)
B  Signing       - MAVLink 2 message signing (13-byte signature block, timestamp replay check)
C  AEAD wrapper  - payload encrypted with an authenticated cipher; header kept readable for
                   routing but authenticated; 4-byte message counter sent with each packet;
                   12-byte nonce rebuilt from sender id + counter, so it is not transmitted.

Each approach exposes the same interface:
    protect(msgid, payload, sender) -> bytes on the link
    accept(frame) -> (ok: bool, reason: str, payload or None)
"""
import hashlib
import struct

from cryptography.hazmat.primitives.ciphers.aead import AESGCM, ChaCha20Poly1305
from cryptography.exceptions import InvalidTag

from . import mavlink_frame as mf

TAG_LEN = 16
COUNTER_LEN = 4
INCOMPAT_ENCRYPTED = 0x02   # experiment-only flag marking an encrypted frame


class Plain:
    name = "A. No protection"

    def __init__(self):
        self.seq = {}

    def protect(self, msgid, payload, sender):
        s = self.seq.get(sender, 0)
        self.seq[sender] = s + 1
        return mf.build_frame(msgid, payload, s, sender[0], sender[1])

    def accept(self, frame):
        try:
            if not mf.check_crc(frame):
                return False, "bad CRC", None
        except (ValueError, KeyError):
            return False, "unparseable", None
        h = mf.parse_header(frame)
        return True, "ok", frame[mf.HEADER_LEN:mf.HEADER_LEN + h["len"]]


class Signing:
    """MAVLink 2 signing as described in the MAVLink developer guide."""
    name = "B. MAVLink 2 signing"
    LINK_ID = 0

    def __init__(self, key: bytes, clock):
        self.key = key
        self.clock = clock          # callable returning a timestamp in 10-microsecond units
        self.seq = {}
        self.last_ts = {}           # (sysid, compid, link_id) -> last accepted timestamp
        self.last_sent_ts = 0

    def _sig(self, key, signed_part, link_id, ts):
        return hashlib.sha256(key + signed_part + bytes([link_id]) + ts.to_bytes(6, "little")).digest()[:6]

    def protect(self, msgid, payload, sender):
        s = self.seq.get(sender, 0)
        self.seq[sender] = s + 1
        frame = mf.build_frame(msgid, payload, s, sender[0], sender[1], incompat=mf.INCOMPAT_SIGNED)
        ts = max(self.clock(), self.last_sent_ts + 1)   # timestamps must increase
        self.last_sent_ts = ts
        return frame + bytes([self.LINK_ID]) + ts.to_bytes(6, "little") + self._sig(self.key, frame, self.LINK_ID, ts)

    def accept(self, frame, key=None):
        key = key or self.key
        try:
            h = mf.parse_header(frame)
        except ValueError:
            return False, "unparseable", None
        if not h["incompat"] & mf.INCOMPAT_SIGNED:
            return False, "unsigned", None
        body_end = mf.HEADER_LEN + h["len"] + mf.CRC_LEN
        body, block = frame[:body_end], frame[body_end:]
        if len(block) != 13 or not mf.check_crc(body):
            return False, "bad CRC or length", None
        link_id, ts, sig = block[0], int.from_bytes(block[1:7], "little"), block[7:]
        if self._sig(key, body, link_id, ts) != sig:
            return False, "bad signature", None
        stream = (h["sysid"], h["compid"], link_id)
        if ts <= self.last_ts.get(stream, -1):
            return False, "replayed (old timestamp)", None
        self.last_ts[stream] = ts
        return True, "ok", frame[mf.HEADER_LEN:mf.HEADER_LEN + h["len"]]


class AEADWrapper:
    """Per-message authenticated encryption with a counter-based replay check.

    replay_window = 0  -> strict: counter must be larger than the last one accepted
    replay_window = 64 -> sliding window: also accepts slightly late packets once
    persist_state      -> keep the replay state across a simulated receiver reboot
    """

    def __init__(self, key: bytes, cipher="chacha20poly1305", replay_window=0, persist_state=True):
        self.cipher_name = cipher
        self.aead = ChaCha20Poly1305(key) if cipher == "chacha20poly1305" else AESGCM(key)
        self.window = replay_window
        self.persist_state = persist_state
        self.tx_counter = {}
        self.rx = {}                # sender -> (highest counter, bitmap of recently seen)
        label = "ChaCha20-Poly1305" if cipher == "chacha20poly1305" else "AES-128-GCM" if len(key) == 16 else "AES-256-GCM"
        mode = f"window {replay_window}" if replay_window else "strict counter"
        self.name = f"C. AEAD wrapper ({label}, {mode})"

    @staticmethod
    def _nonce(sysid, compid, counter):
        return bytes([sysid, compid]) + bytes(6) + counter.to_bytes(4, "little")

    def protect(self, msgid, payload, sender):
        c = self.tx_counter.get(sender, 0) + 1
        self.tx_counter[sender] = c
        header = mf.build_header(len(payload), c, sender[0], sender[1], msgid, incompat=INCOMPAT_ENCRYPTED)
        ct = self.aead.encrypt(self._nonce(sender[0], sender[1], c), payload, header)
        body = header + c.to_bytes(COUNTER_LEN, "little") + ct
        crc = mf.x25_crc(body[1:])
        return body + struct.pack("<H", crc)

    def _replay_ok(self, sender, c):
        hi, bitmap = self.rx.get(sender, (0, 0))
        if c > hi:
            return True
        if self.window == 0:
            return False
        diff = hi - c
        return diff < self.window and not (bitmap >> diff) & 1

    def _record(self, sender, c):
        hi, bitmap = self.rx.get(sender, (0, 0))
        if c > hi:
            bitmap = ((bitmap << (c - hi)) | 1) & ((1 << max(self.window, 1)) - 1)
            hi = c
        else:
            bitmap |= 1 << (hi - c)
        self.rx[sender] = (hi, bitmap)

    def accept(self, frame):
        try:
            h = mf.parse_header(frame)
        except ValueError:
            return False, "unparseable", None
        if not h["incompat"] & INCOMPAT_ENCRYPTED:
            return False, "not encrypted", None
        header = frame[:mf.HEADER_LEN]
        c = int.from_bytes(frame[mf.HEADER_LEN:mf.HEADER_LEN + COUNTER_LEN], "little")
        ct = frame[mf.HEADER_LEN + COUNTER_LEN:-mf.CRC_LEN]
        sender = (h["sysid"], h["compid"])
        if not self._replay_ok(sender, c):
            return False, "replayed (old counter)", None
        try:
            pt = self.aead.decrypt(self._nonce(h["sysid"], h["compid"], c), ct, header)
        except InvalidTag:
            return False, "failed authentication", None
        self._record(sender, c)
        return True, "ok", pt

    def reboot(self):
        """Simulate the receiver restarting. Replay state survives only if persisted."""
        if not self.persist_state:
            self.rx = {}


def overhead_bytes():
    """Bytes added per packet, on top of the MAVLink payload."""
    return {
        "A. No protection": mf.HEADER_LEN + mf.CRC_LEN,                              # 12
        "B. MAVLink 2 signing": mf.HEADER_LEN + mf.CRC_LEN + 13,                     # 25
        "C. AEAD wrapper (any 128-bit-tag cipher)": mf.HEADER_LEN + mf.CRC_LEN + COUNTER_LEN + TAG_LEN,  # 32
    }
