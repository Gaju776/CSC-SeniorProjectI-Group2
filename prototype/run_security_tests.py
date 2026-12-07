"""Security and reliability tests run against every approach on a simulated link.

Writes results/security_tests.csv and prints a table.
Each test states its expected result before running, and records what was observed.
"""
import csv
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
RESULTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
from uavsec import mavlink_frame as mf
from uavsec.protection import Plain, Signing, AEADWrapper

GCS = (255, 190)         # common GCS system/component ids
DRONE1 = (1, 1)
DRONE2 = (2, 1)
SEED = 20261119

KEY_D1 = bytes(range(32))
KEY_D2 = bytes(range(32, 64))
KEY_ROGUE = bytes(64 - i for i in range(32))


class Clock:
    """Signing timestamps in 10-microsecond units, advanced manually."""
    def __init__(self):
        self.t = 10_000_000

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += int(seconds * 100_000)


def make_pair(kind, key=KEY_D1, **kw):
    """Return (sender at GCS, receiver on drone 1) for an approach."""
    if kind == "plain":
        return Plain(), Plain()
    if kind == "signing":
        clk = Clock()
        return Signing(key, clk), Signing(key, clk)
    return AEADWrapper(key, **kw), AEADWrapper(key, **kw)


APPROACHES = [
    ("A. No protection", "plain", {}),
    ("B. MAVLink 2 signing", "signing", {}),
    ("C1. AEAD, strict counter", "aead", dict(replay_window=0)),
    ("C2. AEAD, 64-message window", "aead", dict(replay_window=64)),
]


def cmd():
    return mf.payload_command_long(command=20, target_sys=1)


def t_normal(kind, kw):
    tx, rx = make_pair(kind, **kw)
    ok, reason, pt = rx.accept(tx.protect(mf.MSG_ID["COMMAND_LONG"], cmd(), GCS))
    return ok and pt == cmd(), "accepted, payload intact" if ok and pt == cmd() else reason


def t_altered_payload(kind, kw):
    tx, rx = make_pair(kind, **kw)
    f = bytearray(tx.protect(mf.MSG_ID["COMMAND_LONG"], cmd(), GCS))
    f[mf.HEADER_LEN + 20] ^= 0x01            # flip one bit inside the payload area
    if kind == "plain":                       # an attacker can also fix the CRC on plain MAVLink
        h = mf.parse_header(bytes(f))
        f = bytearray(mf.build_frame(h["msgid"], bytes(f[10:10 + h["len"]]), h["seq"], h["sysid"], h["compid"]))
    elif kind == "signing":                   # fix the CRC too, so only the signature can catch it
        h = mf.parse_header(bytes(f))
        fixed = mf.build_frame(h["msgid"], bytes(f[10:10 + h["len"]]), h["seq"], h["sysid"], h["compid"],
                               incompat=h["incompat"])
        f = bytearray(fixed + bytes(f[len(fixed):]))
    ok, reason, _ = rx.accept(bytes(f))
    return not ok, reason


def t_forged(kind, kw):
    tx, _ = make_pair(kind, key=KEY_ROGUE, **kw)      # attacker device with the wrong key
    _, rx = make_pair(kind, key=KEY_D1, **kw)
    ok, reason, _ = rx.accept(tx.protect(mf.MSG_ID["COMMAND_LONG"], cmd(), GCS))
    return not ok, reason


def t_replay(kind, kw):
    tx, rx = make_pair(kind, **kw)
    captured = tx.protect(mf.MSG_ID["COMMAND_LONG"], cmd(), GCS)
    rx.accept(captured)
    for _ in range(5):                       # normal traffic continues
        if kind == "signing":
            tx.clock.advance(1)
        rx.accept(tx.protect(mf.MSG_ID["HEARTBEAT"], mf.payload_of_length(9), GCS))
    ok, reason, _ = rx.accept(captured)       # attacker resends the captured command
    return not ok, reason


def t_confidential(kind, kw):
    tx, _ = make_pair(kind, **kw)
    payload = mf.payload_global_position()
    on_link = tx.protect(mf.MSG_ID["GLOBAL_POSITION_INT"], payload, DRONE1)
    lat_bytes = payload[4:8]                 # latitude field as it would appear unencrypted
    visible = lat_bytes in on_link
    return not visible, "latitude readable in captured bytes" if visible else "latitude not found in captured bytes"


def t_cross_drone(kind, kw):
    """A message protected for drone 2 must not be accepted by drone 1."""
    if kind == "plain":
        tx, rx = Plain(), Plain()
    elif kind == "signing":                  # signing as deployed: one shared fleet key
        clk = Clock()
        tx, rx = Signing(KEY_D1, clk), Signing(KEY_D1, clk)
    else:                                    # AEAD: separate key per drone
        tx, rx = AEADWrapper(KEY_D2, **kw), AEADWrapper(KEY_D1, **kw)
    ok, reason, _ = rx.accept(tx.protect(mf.MSG_ID["COMMAND_LONG"], mf.payload_command_long(target_sys=2), GCS))
    return not ok, reason if not ok else "drone 1 accepted and could read drone 2's message"


def run_stream(kind, kw, loss=0.0, reorder=0.0, n=1000):
    """Send n telemetry messages over a lossy, reordering link. Count valid messages wrongly rejected."""
    rng = random.Random(SEED)
    tx, rx = make_pair(kind, **kw)
    frames = []
    for _ in range(n):
        if kind == "signing":
            tx.clock.advance(0.02)
        frames.append(tx.protect(mf.MSG_ID["ATTITUDE"], mf.payload_of_length(28), DRONE1))
    delivered = [f for f in frames if rng.random() >= loss]
    i = 0
    while i < len(delivered) - 1:            # swap neighbours to model late arrival
        if rng.random() < reorder:
            delivered[i], delivered[i + 1] = delivered[i + 1], delivered[i]
            i += 2
        else:
            i += 1
    false_rej = sum(1 for f in delivered if not rx.accept(f)[0])
    return len(delivered), false_rej


def t_loss(kind, kw):
    got, rej = run_stream(kind, kw, loss=0.10)
    return rej == 0, f"{rej} of {got} delivered valid messages rejected (10% loss)"


def t_reorder(kind, kw):
    got, rej = run_stream(kind, kw, reorder=0.05)
    return rej == 0, f"{rej} of {got} delivered valid messages rejected (5% arrive late)"


def t_reboot_replay(persist):
    """The drone restarts, then an attacker replays a command captured before the restart.
    Only run for the AEAD wrapper, to compare keeping the counter in memory vs saving it."""
    tx, rx = make_pair("aead", replay_window=64, persist_state=persist)
    captured = tx.protect(mf.MSG_ID["COMMAND_LONG"], cmd(), GCS)
    rx.accept(captured)
    rx.reboot()
    ok, reason, _ = rx.accept(captured)
    return not ok, reason if not ok else "old command accepted after restart"


TESTS = [
    ("T1", "Valid command accepted", "accept", t_normal),
    ("T2", "Altered command rejected", "reject", t_altered_payload),
    ("T3", "Command from wrong-key device rejected", "reject", t_forged),
    ("T4", "Replayed command rejected", "reject", t_replay),
    ("T5", "Position unreadable on the link", "hidden", t_confidential),
    ("T6", "Drone 1 rejects drone 2's command", "reject", t_cross_drone),
    ("T7", "No false rejections at 10% loss", "0 rejected", t_loss),
    ("T8", "No false rejections with late packets", "0 rejected", t_reorder),
]


def main():
    os.makedirs(RESULTS, exist_ok=True)
    rows = []
    for tid, desc, expected, fn in TESTS:
        for label, kind, kw in APPROACHES:
            if kind == "plain" and tid in ("T3",):
                passed, obs = False, "no key exists; any device is accepted"
            else:
                passed, obs = fn(kind, kw)
            rows.append(dict(test=tid, description=desc, approach=label, expected=expected,
                             result="PASS" if passed else "FAIL", observed=obs))
    # Reboot test only for the AEAD wrapper, comparing two state policies
    for persist in (False, True):
        passed, obs = t_reboot_replay(persist)
        rows.append(dict(test="T9", description="Replay after drone restart rejected",
                         approach=f"C2. AEAD, replay state {'saved' if persist else 'kept in memory only'}",
                         expected="reject", result="PASS" if passed else "FAIL", observed=obs))
    with open(os.path.join(RESULTS, "security_tests.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    for r in rows:
        print(f"{r['test']:3} {r['approach']:42} {r['result']:4}  {r['observed']}")


if __name__ == "__main__":
    main()
