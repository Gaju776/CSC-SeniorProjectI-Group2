"""Bytes on the link and processing time per message for each approach.

Processing time = protect on the sender + accept on the receiver, per message, measured on
the machine that runs this script. These are relative numbers for comparing approaches on the
same CPU; a flight controller is much slower and must be measured separately.
Writes results/overhead.csv, processing_time.csv, crypto_time.csv and environment.txt.
"""
import csv
import os
import platform
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
RESULTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
from uavsec import mavlink_frame as mf
from uavsec.protection import Plain, Signing, AEADWrapper

SENDER = (1, 1)
SIZES = [("HEARTBEAT", 9), ("ATTITUDE", 28), ("COMMAND_LONG", 33), ("Largest MAVLink payload", 255)]
N = 20000
RUNS = 5


class Clock:
    t = 10_000_000

    def __call__(self):
        Clock.t += 1
        return Clock.t


def approaches():
    k32, k16 = bytes(range(32)), bytes(range(16))
    clk = Clock()
    return [
        ("A. No protection", lambda: (Plain(), Plain())),
        ("B. MAVLink 2 signing (SHA-256)", lambda: (Signing(k32, clk), Signing(k32, clk))),
        ("C. AEAD, ChaCha20-Poly1305", lambda: (AEADWrapper(k32, "chacha20poly1305", 64), AEADWrapper(k32, "chacha20poly1305", 64))),
        ("C. AEAD, AES-128-GCM", lambda: (AEADWrapper(k16, "aesgcm", 64), AEADWrapper(k16, "aesgcm", 64))),
    ]


def crypto_only():
    """Time only the cryptographic step (sender + receiver), without the Python framing code.

    The end-to-end numbers above are dominated by the pure-Python CRC, so they hide the cost of
    the cryptography itself. This isolates it: one signature computed twice (sign and verify),
    or one encrypt plus one decrypt.
    """
    import hashlib
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM, ChaCha20Poly1305
    k32, k16 = bytes(range(32)), bytes(range(16))
    chacha, gcm = ChaCha20Poly1305(k32), AESGCM(k16)
    header = bytes(10)
    rows = []
    for msg, n in SIZES:
        data = mf.payload_of_length(n)
        signed_part = header + data + bytes(2)
        ops = {
            "B. Signing: SHA-256 signature, sign + verify":
                lambda: (hashlib.sha256(k32 + signed_part + bytes(7)).digest()[:6],
                         hashlib.sha256(k32 + signed_part + bytes(7)).digest()[:6]),
            "C. ChaCha20-Poly1305: encrypt + decrypt":
                lambda: chacha.decrypt(bytes(12), chacha.encrypt(bytes(12), data, header), header),
            "C. AES-128-GCM: encrypt + decrypt":
                lambda: gcm.decrypt(bytes(12), gcm.encrypt(bytes(12), data, header), header),
        }
        for name, op in ops.items():
            samples = []
            for _ in range(RUNS):
                t0 = time.perf_counter()
                for _ in range(N):
                    op()
                samples.append((time.perf_counter() - t0) / N * 1e6)
            rows.append(dict(operation=name, message=msg, payload_bytes=n,
                             median_us_per_message=round(statistics.median(samples), 2),
                             min_us=round(min(samples), 2), max_us=round(max(samples), 2)))
    return rows


def main():
    os.makedirs(RESULTS, exist_ok=True)
    size_rows, time_rows = [], []
    for name, make in approaches():
        for msg, n in SIZES:
            msgid = mf.MSG_ID.get(msg, 30)
            payload = mf.payload_of_length(n)
            tx, rx = make()
            frame = tx.protect(msgid, payload, SENDER)
            size_rows.append(dict(approach=name, message=msg, payload_bytes=n,
                                  bytes_on_link=len(frame), added_bytes=len(frame) - n))
            samples = []
            for _ in range(RUNS):
                tx, rx = make()
                t0 = time.perf_counter()
                for _ in range(N):
                    ok, _, _ = rx.accept(tx.protect(msgid, payload, SENDER))
                elapsed = time.perf_counter() - t0
                assert ok
                samples.append(elapsed / N * 1e6)
            time_rows.append(dict(approach=name, message=msg, payload_bytes=n,
                                  median_us_per_message=round(statistics.median(samples), 2),
                                  min_us=round(min(samples), 2), max_us=round(max(samples), 2),
                                  runs=RUNS, messages_per_run=N))
    crypto_rows = crypto_only()
    with open(os.path.join(RESULTS, "crypto_time.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=crypto_rows[0].keys()); w.writeheader(); w.writerows(crypto_rows)
    for r in crypto_rows:
        print(f"CRYPTO {r['operation']:44} {r['payload_bytes']:4} B  {r['median_us_per_message']:6} us")
    with open(os.path.join(RESULTS, "overhead.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=size_rows[0].keys()); w.writeheader(); w.writerows(size_rows)
    with open(os.path.join(RESULTS, "processing_time.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=time_rows[0].keys()); w.writeheader(); w.writerows(time_rows)
    with open(os.path.join(RESULTS, "environment.txt"), "w") as f:
        f.write(f"python {platform.python_version()}\n{platform.platform()}\n{platform.processor() or platform.machine()}\n")
    for r in size_rows:
        print(f"{r['approach']:34} {r['message']:24} {r['payload_bytes']:4} -> {r['bytes_on_link']:4} bytes (+{r['added_bytes']})")
    for r in time_rows:
        print(f"{r['approach']:34} {r['message']:24} {r['median_us_per_message']:8} us  ({r['min_us']}-{r['max_us']})")


if __name__ == "__main__":
    main()
