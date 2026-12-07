"""End-to-end run: normal test, drone-proxy restart test, and benchmark against the baseline.

    python run_end_to_end.py            full run (about 30 seconds)
    python run_end_to_end.py --quick    fewer benchmark commands (used by CI)

Writes evidence/e2e_results.json, evidence/benchmark.csv, evidence/run_log.txt and the
event logs of each proxy under evidence/state/.
"""
import argparse
import csv
import json
import os
import platform
import shutil
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from uavsec import mavlink_frame as mf
from uavsec.secure_link import SecureEndpoint, B
from uavsec.udp_path import GCS_ID, LinkEmulator, MockAutopilot, Proxy, TestGCS

EVIDENCE = os.path.join(HERE, "evidence")
DRONE = 1
KEY = bytes.fromhex("9f3c" + "11" * 30)       # test key only
LOG = []


def say(msg):
    print(msg)
    LOG.append(msg)


def build_path(state, protect=True, loss=0.0):
    autopilot = MockAutopilot(DRONE)
    gcs_ep = SecureEndpoint(*GCS_ID, {DRONE: KEY}, os.path.join(state, "gcs"))
    drone_ep = SecureEndpoint(DRONE, 1, {GCS_ID[0]: KEY}, os.path.join(state, "drone1"))
    gcs_proxy = Proxy(gcs_ep, None, protect)
    drone_proxy = Proxy(drone_ep, autopilot.addr, protect, default_peer=GCS_ID[0])
    link = LinkEmulator(gcs_proxy, drone_proxy, loss=loss)
    for p in (autopilot, gcs_proxy, drone_proxy, link):
        p.start()
    return dict(autopilot=autopilot, gcs_ep=gcs_ep, drone_ep=drone_ep, gcs_proxy=gcs_proxy,
                drone_proxy=drone_proxy, link=link, client=TestGCS(gcs_proxy.local_addr))


def stop(path):
    for k in ("gcs_proxy", "drone_proxy", "link", "autopilot"):
        path[k].stop()


def restart_drone_proxy(path, state, keep_counter_file=True):
    """Simulates the drone-side proxy process restarting: memory is lost, files stay."""
    path["drone_proxy"].stop()
    if not keep_counter_file:
        os.remove(os.path.join(state, "drone1", "counters.json"))
    ep = SecureEndpoint(DRONE, 1, {GCS_ID[0]: KEY}, os.path.join(state, "drone1"))
    proxy = Proxy(ep, path["autopilot"].addr, True, default_peer=GCS_ID[0])
    path["link"].attach_drone(proxy)
    proxy.start()
    proxy.send_resync()
    time.sleep(0.2)
    path["drone_ep"], path["drone_proxy"] = ep, proxy


def last_uplink_command(link):
    """The most recent protected COMMAND_LONG frame seen on the link (what an attacker would record)."""
    for direction, data in reversed(link.captured):
        if direction == "up" and mf.parse_header(data)["msgid"] == mf.MSG_ID["COMMAND_LONG"]:
            return data


def test_normal(state):
    say("\n== TS1 normal operation ==")
    path = build_path(state)
    ok, ms, plain_len = path["client"].send_command(DRONE, command=20)
    frame = last_uplink_command(path["link"])
    readable = mf.payload_command_long(20, DRONE)[28:31] in frame
    result = dict(ack_received=ok, round_trip_ms=round(ms, 3) if ms else None, autopilot_mode=path["autopilot"].mode,
                  plain_frame_bytes=plain_len, protected_frame_bytes=len(frame),
                  command_bytes_readable_on_link=readable, rejected_at_drone=list(path["drone_proxy"].rejected))
    for k, v in result.items():
        say(f"  {k}: {v}")
    stop(path)
    result["passed"] = ok and path["autopilot"].mode == "RTL" and not readable and not result["rejected_at_drone"]
    say(f"  RESULT: {'PASS' if result['passed'] else 'FAIL'}")
    return result


def test_restart(state, keep_counter_file):
    label = "saved counters" if keep_counter_file else "counter file deleted before restart"
    say(f"\n== TS3 drone proxy restart ({label}) ==")
    path = build_path(state)
    for _ in range(5):
        path["client"].send_command(DRONE, command=20)
    captured = last_uplink_command(path["link"])
    captured_counter = int.from_bytes(captured[10:14], "little")
    before = len(path["autopilot"].commands_executed)
    drone_sent_before = set(path["drone_ep"].sent_counters)
    restart_drone_proxy(path, state, keep_counter_file)
    path["link"].inject_to_drone(captured)                # attacker replays the recorded command
    time.sleep(0.3)
    replay_executed = len(path["autopilot"].commands_executed) > before
    ok_after, _, _ = path["client"].send_command(DRONE, command=20)
    sent = path["gcs_ep"].sent_counters
    reused = len(sent) != len(set(sent))
    drone_reused = sorted(c for _, c in drone_sent_before & set(path["drone_ep"].sent_counters))
    result = dict(captured_counter=captured_counter, replay_executed_by_autopilot=replay_executed,
                  drone_rejections_after_restart=list(path["drone_proxy"].rejected),
                  next_real_command_acknowledged=ok_after,
                  gcs_next_counter_after_resync=path["gcs_ep"].send[DRONE]["next"],
                  drone_restart_floor=path["drone_ep"].recv[GCS_ID[0]]["floor"],
                  any_counter_reused_by_gcs=reused,
                  counters_reused_by_drone_after_restart=drone_reused,
                  counter_file_writes_gcs=path["gcs_ep"].store.writes)
    for k, v in result.items():
        say(f"  {k}: {v}")
    stop(path)
    result["passed"] = (not replay_executed) and ok_after and not reused and not drone_reused
    say(f"  RESULT: {'PASS' if result['passed'] else 'FAIL'}")
    return result


def benchmark(state, n):
    say(f"\n== TS5 benchmark: {n} commands, command-to-acknowledgment round trip ==")
    rows, summary = [], {}
    for protect in (False, True):
        name = "protected" if protect else "baseline (plain MAVLink, proxies pass through)"
        path = build_path(os.path.join(state, "bench_" + ("p" if protect else "b")), protect)
        path["client"].send_command(DRONE)                  # warm-up, not counted
        times, failures = [], 0
        for i in range(n):
            ok, ms, _ = path["client"].send_command(DRONE)
            if ok:
                times.append(ms)
                rows.append(dict(mode=name, command=i + 1, round_trip_ms=round(ms, 4)))
            else:
                failures += 1
                rows.append(dict(mode=name, command=i + 1, round_trip_ms="timeout"))
        link_bytes = path["link"].bytes_carried
        stop(path)
        times.sort()
        summary[name] = dict(commands=n, acknowledged=len(times), timeouts=failures,
                             median_ms=round(statistics.median(times), 3),
                             p95_ms=round(times[int(0.95 * (len(times) - 1))], 3),
                             max_ms=round(times[-1], 3), link_bytes_per_command=round(link_bytes / (n + 1), 1))
        say(f"  {name}: {summary[name]}")
    p, b = summary["protected"], summary["baseline (plain MAVLink, proxies pass through)"]
    summary["added_median_ms"] = round(p["median_ms"] - b["median_ms"], 3)
    summary["added_p95_ms"] = round(p["p95_ms"] - b["p95_ms"], 3)
    say(f"  added by protection: median {summary['added_median_ms']} ms, 95th percentile {summary['added_p95_ms']} ms")
    with open(os.path.join(EVIDENCE, "benchmark.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["mode", "command", "round_trip_ms"])
        w.writeheader(); w.writerows(rows)
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="100 benchmark commands instead of 1000")
    args = ap.parse_args()
    state = os.path.join(EVIDENCE, "state")
    shutil.rmtree(state, ignore_errors=True)
    os.makedirs(state)
    say(f"run started {time.strftime('%Y-%m-%d %H:%M:%S')}; python {platform.python_version()}; {platform.platform()}; "
        f"{platform.processor() or platform.machine()}; block size {B}")
    results = dict(
        normal=test_normal(os.path.join(state, "ts1")),
        restart_saved=test_restart(os.path.join(state, "ts3_saved"), True),
        restart_without_file=test_restart(os.path.join(state, "ts3_nofile"), False),
        benchmark=benchmark(state, 100 if args.quick else 1000),
    )
    with open(os.path.join(EVIDENCE, "e2e_results.json"), "w") as f:
        json.dump(results, f, indent=2)
    with open(os.path.join(EVIDENCE, "run_log.txt"), "w") as f:
        f.write("\n".join(LOG) + "\n")
    # The required behaviors: TS1 and TS3 with saved counters must pass.
    # TS3 without the counter file is expected to FAIL; it shows why the file is needed.
    ok = results["normal"]["passed"] and results["restart_saved"]["passed"]
    print("\nREQUIRED TESTS:", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
