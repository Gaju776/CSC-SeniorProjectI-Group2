"""Share of a shared telemetry radio used by 1-10 drones, for each approach.

Uses the measured bytes-per-packet from run_benchmarks.py's framing and an ASSUMED message mix.
All drones are assumed to share one radio channel (worst case). Writes results/bandwidth.csv
and results/link_use.png.
"""
import csv
import os

RESULTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

LINK_BITS_PER_S = 57_600        # assumed telemetry radio serial rate
BITS_PER_BYTE = 10              # 8 data bits + start + stop bit on a serial link
CAPACITY_BYTES_PER_S = LINK_BITS_PER_S / BITS_PER_BYTE
TARGET = 0.80                   # proposed limit: stay below 80% of capacity

# Assumed telemetry mix per drone: (message, payload bytes, messages per second)
DOWNLINK = [("HEARTBEAT", 9, 1), ("SYS_STATUS", 31, 2), ("GPS_RAW_INT", 30, 2),
            ("GLOBAL_POSITION_INT", 28, 4), ("ATTITUDE", 28, 10), ("VFR_HUD", 20, 4)]
UPLINK_PER_DRONE = [("HEARTBEAT", 9, 1)]
MANUAL_CONTROL = [("MANUAL_CONTROL", 11, 20)]   # only for the drone flown by hand

# Bytes added per packet on top of the payload (from the prototype framing)
APPROACHES = {
    "A. No protection": 12,
    "B. MAVLink 2 signing": 25,
    "C. AEAD wrapper (ChaCha20, AES-GCM or Ascon)": 32,
}


def bytes_per_second(msgs, added):
    return sum((size + added) * rate for _, size, rate in msgs)


def link_use(n_drones, added, manual_drones=0):
    per_drone = bytes_per_second(DOWNLINK + UPLINK_PER_DRONE, added)
    total = n_drones * per_drone + manual_drones * bytes_per_second(MANUAL_CONTROL, added)
    return total / CAPACITY_BYTES_PER_S


def main():
    os.makedirs(RESULTS, exist_ok=True)
    rows = []
    for name, added in APPROACHES.items():
        for n in range(1, 11):
            rows.append(dict(approach=name, drones=n,
                             autonomous_pct=round(100 * link_use(n, added), 1),
                             one_manual_pct=round(100 * link_use(n, added, manual_drones=1), 1)))
    with open(os.path.join(RESULTS, "bandwidth.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys()); w.writeheader(); w.writerows(rows)

    msgs = sum(r for _, _, r in DOWNLINK + UPLINK_PER_DRONE)
    print(f"capacity {CAPACITY_BYTES_PER_S:.0f} bytes/s; {msgs} messages/s per drone")
    for name, added in APPROACHES.items():
        fit = max(n for n in range(1, 31) if link_use(n, added) < TARGET)
        fit_m = max(n for n in range(1, 31) if link_use(n, added, 1) < TARGET)
        print(f"{name:46} 1 drone {100*link_use(1, added):5.1f}%  3 drones {100*link_use(3, added):5.1f}%  "
              f"max drones under 80%: autonomous {fit}, with one manual {fit_m}")
    for name, added in APPROACHES.items():
        airtime = (33 + added) * BITS_PER_BYTE / LINK_BITS_PER_S * 1000
        print(f"COMMAND_LONG airtime {name:46} {33 + added} bytes = {airtime:.1f} ms")

    # Chart: one line per approach, 80% proposed limit as a reference line
    colors = ["#2a78d6", "#eb6834", "#1baf7a"]
    fig, ax = plt.subplots(figsize=(7.2, 4.0), dpi=200)
    xs = list(range(1, 7))
    for (name, added), c in zip(APPROACHES.items(), colors):
        ys = [100 * link_use(n, added, manual_drones=1) for n in xs]
        ax.plot(xs, ys, color=c, linewidth=2, marker="o", markersize=4, label=name)
        ax.annotate(name.split(" (")[0].split(". ")[1], (xs[-1], ys[-1]), xytext=(7, 0),
                    textcoords="offset points", va="center", fontsize=8, color="#0b0b0b")
    ax.axhline(100 * TARGET, color="#52514e", linewidth=1, linestyle="--")
    ax.text(4.75, 100 * TARGET - 7, "Proposed limit: 80%", fontsize=8, color="#52514e")
    ax.set_xticks(xs)
    ax.set_xlabel("Number of drones sharing one 57.6 kbit/s radio (one flown by hand)", fontsize=9)
    ax.set_ylabel("Share of link capacity used (%)", fontsize=9)
    ax.set_ylim(0, 180)
    ax.set_xlim(0.7, 7.3)
    ax.grid(axis="y", color="#e6e5e0", linewidth=0.8)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.spines["left"].set_color("#a3a29d"); ax.spines["bottom"].set_color("#a3a29d")
    ax.tick_params(colors="#52514e", labelsize=8)
    ax.legend(loc="upper left", fontsize=8, frameon=False)
    fig.tight_layout()
    fig.savefig(os.path.join(RESULTS, "link_use.png"))


if __name__ == "__main__":
    main()
