"""End-to-end run of prototype v0.3: normal and adverse tests, and the benchmark against the baseline.

    python run_end_to_end.py            full run (about 2 minutes)
    python run_end_to_end.py --quick    shorter benchmark and radio runs (used by CI)

Every test enrolls fresh random keys first (F1). Writes evidence/e2e_results.json,
evidence/benchmark.csv, evidence/radio_load.csv, evidence/run_log.txt and each proxy's
keys.json (test keys only), counters.json and events.log under evidence/state/.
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
from uavsec.enrollment import enroll, revoke
from uavsec.secure_link import B, SecureEndpoint, StartupRefused
from uavsec.udp_path import (GCS_ID, LinkEmulator, MockAutopilot, Proxy, TestGCS,
                             payload_manual_control)

EVIDENCE = os.path.join(HERE, "evidence")
RADIO_BPS = 57_600
CAPACITY = RADIO_BPS / 10                      # bytes per second on a serial link
LOG = []


def say(msg):
    print(msg)
    LOG.append(msg)


# ---------------------------------------------------------------- building the path
def drone_dir(state, d):
    return os.path.join(state, f"drone{d}")


def build_path(state, drones=(1,), protect=True, **link_options):
    gcs_dir = os.path.join(state, "gcs")
    if protect and not os.path.exists(os.path.join(gcs_dir, "keys.json")):
        for d in drones:
            enroll(gcs_dir, drone_dir(state, d), d)
    gcs_ep = SecureEndpoint(*GCS_ID, gcs_dir) if protect else None
    gcs_proxy = Proxy(gcs_ep, None, protect)
    path = dict(state=state, drones=list(drones), gcs_ep=gcs_ep, gcs_proxy=gcs_proxy,
                autopilot={}, drone_ep={}, drone_proxy={})
    for d in drones:
        ap = MockAutopilot(d)
        ep = SecureEndpoint(d, 1, drone_dir(state, d)) if protect else None
        path["autopilot"][d], path["drone_ep"][d] = ap, ep
        path["drone_proxy"][d] = Proxy(ep, ap.addr, protect, default_peer=GCS_ID[0])
        ap.proxy_addr = path["drone_proxy"][d].local_addr
    path["link"] = LinkEmulator(gcs_proxy, path["drone_proxy"], **link_options)
    for part in [gcs_proxy, path["link"], *path["autopilot"].values(), *path["drone_proxy"].values()]:
        part.start()
    path["client"] = TestGCS(gcs_proxy.local_addr)
    return path


def stop(path):
    for part in [path["gcs_proxy"], path["link"], *path["drone_proxy"].values(), *path["autopilot"].values()]:
        part.stop()


def start_drone_proxy(path, d):
    """Start drone d's proxy from its saved files (a process restart: memory lost, files kept)."""
    ep = SecureEndpoint(d, 1, drone_dir(path["state"], d))       # may raise StartupRefused
    proxy = Proxy(ep, path["autopilot"][d].addr, True, default_peer=GCS_ID[0])
    path["link"].attach_drone(d, proxy)
    proxy.start()
    proxy.send_resync()
    time.sleep(0.2)
    path["drone_ep"][d], path["drone_proxy"][d] = ep, proxy


def restart_gcs_proxy(path):
    path["gcs_proxy"].stop()
    ep = SecureEndpoint(*GCS_ID, os.path.join(path["state"], "gcs"))
    proxy = Proxy(ep, None, True)
    proxy.link_peers = dict(path["gcs_proxy"].link_peers)
    path["link"].gcs_proxy = proxy
    proxy.start()
    proxy.send_resync()
    time.sleep(0.2)
    path["gcs_ep"], path["gcs_proxy"] = ep, proxy
    path["client"] = TestGCS(proxy.local_addr)


def last_uplink_command(link, d=1):
    """The most recent protected COMMAND_LONG to drone d seen on the link (what an attacker records)."""
    for direction, drone, data in reversed(link.captured):
        if direction == "up" and drone == d and mf.parse_header(data)["msgid"] == mf.MSG_ID["COMMAND_LONG"]:
            return data


def counter_of(frame):
    return int.from_bytes(frame[10:14], "little")


def events(path_dir):
    p = os.path.join(path_dir, "events.log")
    return open(p).read().splitlines() if os.path.exists(p) else []


def report(name, result, passed):
    for k, v in result.items():
        say(f"  {k}: {v}")
    result["passed"] = bool(passed)
    say(f"  RESULT: {'PASS' if passed else 'FAIL'}")
    return result


# ---------------------------------------------------------------- tests
def test_normal(state):
    say("\n== TS1 normal operation: command and telemetry (F1, F2, F3, C3) ==")
    path = build_path(state)
    ok, ms, plain_len = path["client"].send_command(1, command=20)
    frame = last_uplink_command(path["link"])
    readable = mf.payload_command_long(20, 1)[28:31] in frame
    ap = path["autopilot"][1]
    ap.stream_telemetry(5.0)
    path["client"].poll(5.5)
    sent, got = ap.sent_positions, path["client"].positions.get(1, [])
    lat_bytes = sent[0][0].to_bytes(4, "little", signed=True) if sent else b"?"
    lat_readable = any(lat_bytes in data for direction, _, data in path["link"].captured if direction == "down")
    stop(path)
    result = dict(ack_received=ok, round_trip_ms=round(ms, 3) if ms else None, autopilot_mode=ap.mode,
                  plain_frame_bytes=plain_len, protected_frame_bytes=len(frame),
                  command_bytes_readable_on_link=readable,
                  positions_sent=len(sent), positions_received=len(got), positions_identical=sent == got,
                  latitude_readable_on_link=lat_readable,
                  rejections=events(os.path.join(state, "gcs")) + events(drone_dir(state, 1)))
    return report("TS1", result, ok and ap.mode == "RTL" and not readable and sent and sent == got
                  and not lat_readable and not result["rejections"])


def test_replay(state):
    say("\n== TS2 no command acted on twice (C2, F5) ==")
    path = build_path(state)
    ap, link = path["autopilot"][1], path["link"]
    path["client"].send_command(1)
    captured = last_uplink_command(link)
    time.sleep(2.0)                                             # (a) resend 2 s later
    before = len(ap.commands_executed)
    link.inject_to_drone(1, captured)
    time.sleep(0.2)
    a_executed = len(ap.commands_executed) > before
    link.hold_next_uplink_command = True                        # (b) intercept a fresh command...
    path["client"].send_command(1, timeout=0.3)
    fresh = link.held
    before = len(ap.commands_executed)
    link.inject_to_drone(1, fresh)                              # ...and deliver two copies at once
    link.inject_to_drone(1, fresh)
    time.sleep(0.3)
    b_executed = len(ap.commands_executed) - before
    sent_before_restart = {c for _, c in path["gcs_ep"].sent_counters}
    restart_gcs_proxy(path)                                     # (c) GCS proxy restarts
    before = len(ap.commands_executed)
    link.inject_to_drone(1, captured)
    time.sleep(0.2)
    c_executed = len(ap.commands_executed) > before
    ok_after, _, _ = path["client"].send_command(1)
    reused = sent_before_restart & {c for _, c in path["gcs_ep"].sent_counters}
    stop(path)
    log = events(drone_dir(state, 1))
    result = dict(a_replay_after_2s_executed=a_executed, b_two_copies_executed=b_executed,
                  c_replay_after_gcs_restart_executed=c_executed, next_command_acknowledged=ok_after,
                  gcs_counters_reused_after_restart=sorted(reused), drone_log=log)
    return report("TS2", result, not a_executed and b_executed == 1 and not c_executed and ok_after
                  and not reused and sum("REPLAYED" in l for l in log) == 3)


def test_restart(state, keep_counter_file):
    label = "saved counters" if keep_counter_file else "counter file lost"
    say(f"\n== TS3 drone 1 proxy restarts, three drones ({label}) (S2, C2, rule D3) ==")
    path = build_path(state, drones=(1, 2, 3))
    for _ in range(5):
        for d in (1, 2, 3):
            path["client"].send_command(d)
    captured = last_uplink_command(path["link"], 1)
    ap = path["autopilot"][1]
    drone_sent_before = {c for _, c in path["drone_ep"][1].sent_counters}
    path["drone_proxy"][1].stop()
    if not keep_counter_file:
        os.remove(os.path.join(drone_dir(state, 1), "counters.json"))
    result = dict(captured_counter=counter_of(captured))
    refused = None
    try:
        start_drone_proxy(path, 1)
    except StartupRefused as e:
        refused = str(e)
    result["startup_refused"] = refused
    before = len(ap.commands_executed)
    path["link"].inject_to_drone(1, captured)                  # attacker replays the recorded command
    time.sleep(0.3)
    result["replay_executed_by_autopilot"] = len(ap.commands_executed) > before
    if refused:
        # Recovery (Section 11.3): enroll a new key for drone 1 on the ground, reload it at the GCS,
        # start the drone proxy again. The other drones keep flying with their own keys.
        enroll(os.path.join(state, "gcs"), drone_dir(state, 1), 1, replace=True)
        path["gcs_ep"].reload_peer(1)
        start_drone_proxy(path, 1)
        before = len(ap.commands_executed)
        path["link"].inject_to_drone(1, captured)              # old frame, old key
        time.sleep(0.3)
        result["replay_after_new_key_executed"] = len(ap.commands_executed) > before
    ok_after, _, _ = path["client"].send_command(1)
    others = [path["client"].send_command(d)[0] for d in (2, 3)]
    reused = sorted(drone_sent_before & {c for _, c in path["drone_ep"][1].sent_counters})
    stop(path)
    result.update(next_real_command_acknowledged=ok_after, drones_2_and_3_acknowledged=others,
                  gcs_next_counter_for_drone_1=path["gcs_ep"].send[1]["next"],
                  drone_1_restart_floor=path["drone_ep"][1].recv[GCS_ID[0]]["floor"],
                  counters_reused_by_drone_1_with_same_key=reused if keep_counter_file else "new key: not applicable",
                  drone_1_log=events(drone_dir(state, 1)))
    passed = (not result["replay_executed_by_autopilot"] and ok_after and all(others)
              and not result.get("replay_after_new_key_executed") and (refused is None) == keep_counter_file
              and (not keep_counter_file or not reused))
    return report("TS3", result, passed)


def test_altered_forged(state):
    say("\n== TS4 altered and forged frames (C1, M2) ==")
    path = build_path(state)
    ap, link = path["autopilot"][1], path["link"]
    link.hold_next_uplink_command = True                        # a valid frame the drone has not seen yet
    path["client"].send_command(1, timeout=0.3)
    good = link.held
    before = len(ap.commands_executed)
    body_start, body_end = 14, len(good) - 2                    # encrypted payload and tag
    for i in range(100):
        f = bytearray(good)
        f[body_start + (i * 7) % (body_end - body_start)] ^= 1 << (i % 8)
        link.inject_to_drone(1, bytes(f))
    from uavsec.secure_link import SecureEndpoint as _E   # a forger with the wrong key
    forger_dir = os.path.join(state, "forger")
    enroll(os.path.join(forger_dir, "gcs"), os.path.join(forger_dir, "d"), 1)
    forger = _E(*GCS_ID, os.path.join(forger_dir, "gcs"))
    forger.send[1]["next"] = 10_000_000                         # very high counters
    for _ in range(100):
        link.inject_to_drone(1, forger.protect(1, mf.MSG_ID["COMMAND_LONG"], mf.payload_command_long(20, 1)))
    time.sleep(0.5)
    executed = len(ap.commands_executed) - before
    ok_after, _, _ = path["client"].send_command(1)
    stop(path)
    log = events(drone_dir(state, 1))
    result = dict(frames_sent=200, executed=executed, auth_failed_logged=sum("AUTH_FAILED" in l for l in log),
                  drone_highest_after=path["drone_ep"][1].recv[GCS_ID[0]]["highest"],
                  next_real_command_acknowledged=ok_after)
    return report("TS4", result, executed == 0 and result["auth_failed_logged"] == 200 and ok_after)


def test_per_drone(state):
    say("\n== TS6 per-drone keys and revocation (F4, M3) ==")
    path = build_path(state, drones=(1, 2, 3))
    c = path["client"]
    ok2, _, _ = c.send_command(2)
    executed = {d: len(path["autopilot"][d].commands_executed) for d in (1, 2, 3)}
    frame2 = last_uplink_command(path["link"], 2)
    path["link"].inject_to_drone(1, frame2)                    # drone 2's command delivered to drone 1
    time.sleep(0.2)
    cross = len(path["autopilot"][1].commands_executed) - executed[1]
    revoke(os.path.join(state, "gcs"), 3)                      # drone 3 is lost: revoke its key
    path["gcs_ep"].reload_peer(3)
    ok3, _, _ = c.send_command(3, timeout=0.5)
    path["autopilot"][3].stream_telemetry(1.0)
    c.poll(1.3)
    ok1, _, _ = c.send_command(1)
    ok2b, _, _ = c.send_command(2)
    stop(path)
    gcs_log = events(os.path.join(state, "gcs"))
    result = dict(command_to_drone_2_acknowledged=ok2, executed_after_command_to_2=executed,
                  drone_2_frame_executed_by_drone_1=cross,
                  drone_1_log=events(drone_dir(state, 1)),
                  command_to_revoked_drone_3_acknowledged=ok3,
                  gcs_send_refused=path["gcs_proxy"].send_errors[:1],
                  revoked_frames_rejected_at_gcs=sum("REVOKED" in l for l in gcs_log),
                  drones_1_and_2_after_revocation=[ok1, ok2b])
    return report("TS6", result, ok2 and executed == {1: 0, 2: 1, 3: 0} and cross == 0 and not ok3
                  and result["revoked_frames_rejected_at_gcs"] > 0 and ok1 and ok2b)


def test_storage_failure(state):
    say("\n== TS7 counter file cannot be written (S3) ==")
    path = build_path(state)
    store = path["gcs_ep"].store
    real_save = store.save

    def failing_save(*a):
        raise OSError(28, "No space left on device (simulated)")
    store.save = failing_save
    ok_fail, _, _ = path["client"].send_command(1, timeout=0.5)
    sent_while_failed = list(path["gcs_ep"].sent_counters)
    store.save = real_save
    ok_after, _, _ = path["client"].send_command(1)
    stop(path)
    log = events(os.path.join(state, "gcs"))
    result = dict(command_acknowledged_while_failing=ok_fail, counters_used_while_failing=sent_while_failed,
                  gcs_log=log, command_acknowledged_after_storage_fixed=ok_after)
    return report("TS7", result, not ok_fail and not sent_while_failed and any("STORAGE_FAILED" in l for l in log) and ok_after)


# ---------------------------------------------------------------- measurements
def benchmark(state, n):
    say(f"\n== TS5a benchmark, no radio limits: {n} commands, command-to-acknowledgment round trip ==")
    rows, summary = [], {}
    for protect in (False, True):
        name = "protected" if protect else "baseline"
        path = build_path(os.path.join(state, "bench_" + name), protect=protect)
        path["client"].send_command(1)                         # warm-up, not counted
        times, failures = [], 0
        for i in range(n):
            ok, ms, _ = path["client"].send_command(1)
            rows.append(dict(mode=name, command=i + 1, round_trip_ms=round(ms, 4) if ok else "timeout"))
            if ok:
                times.append(ms)
            else:
                failures += 1
        link_bytes = path["link"].bytes_carried
        stop(path)
        times.sort()
        summary[name] = dict(commands=n, acknowledged=len(times), timeouts=failures,
                             median_ms=round(statistics.median(times), 3),
                             p95_ms=round(times[int(0.95 * (len(times) - 1))], 3),
                             max_ms=round(times[-1], 3), link_bytes_per_command=round(link_bytes / (n + 1), 1))
        say(f"  {name}: {summary[name]}")
    summary["added_median_ms"] = round(summary["protected"]["median_ms"] - summary["baseline"]["median_ms"], 3)
    summary["added_p95_ms"] = round(summary["protected"]["p95_ms"] - summary["baseline"]["p95_ms"], 3)
    say(f"  added by protection: median {summary['added_median_ms']} ms, 95th percentile {summary['added_p95_ms']} ms")
    with open(os.path.join(EVIDENCE, "benchmark.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["mode", "command", "round_trip_ms"])
        w.writeheader(); w.writerows(rows)
    return summary


def radio_run(state, protect, seconds, loss, commands):
    """Three drones on one emulated 57.6 kbit/s radio. Drone 3 is flown by hand (20 MANUAL_CONTROL/s).
    Every drone streams the assumed telemetry mix; the GCS sends a heartbeat each second."""
    path = build_path(state, drones=(1, 2, 3), protect=protect, rate_bps=RADIO_BPS, loss=loss, seed=7)
    c = path["client"]
    for d in (1, 2, 3):
        path["autopilot"][d].proxy_addr = path["drone_proxy"][d].local_addr
        path["autopilot"][d].stream_telemetry(seconds)
    t0 = time.perf_counter()
    next_hb = next_mc = next_cmd = t0
    i = 0
    while time.perf_counter() - t0 < seconds:
        now = time.perf_counter()
        if now >= next_hb:
            c.send(mf.MSG_ID["HEARTBEAT"], mf.payload_of_length(9)); next_hb += 1.0
        if now >= next_mc:
            i += 1; c.send(mf.MSG_ID["MANUAL_CONTROL"], payload_manual_control(3, i)); next_mc += 0.05
        if commands and now >= next_cmd:
            c.send_command_nowait(1); next_cmd += 0.25
        c.poll(0.002)
    c.poll(1.0)
    stop(path)
    secs = sorted(path["link"].per_second.items())[1:-1]        # whole seconds only
    use = [100 * b / CAPACITY for _, b in secs]
    executed = {seq: t for t, _, seq in path["autopilot"][1].commands_executed}
    delays = sorted((executed[s] - t) * 1000 for s, t in c.sent_at.items() if s in executed)
    return dict(avg_link_use_pct=round(statistics.mean(use), 1), max_link_use_pct=round(max(use), 1),
                commands_sent=len(c.sent_at), commands_arrived=len(delays),
                one_way_median_ms=round(statistics.median(delays), 2) if delays else None,
                one_way_p95_ms=round(delays[int(0.95 * (len(delays) - 1))], 2) if delays else None,
                manual_control_received_by_drone_3=path["autopilot"][3].manual_received), delays


def radio_load(state, seconds):
    say(f"\n== TS5b three drones on one emulated 57.6 kbit/s radio, one flown by hand ({seconds} s per run) ==")
    out, rows = {}, []
    for protect in (False, True):
        name = "protected" if protect else "baseline"
        q2, _ = radio_run(os.path.join(state, f"radio_q2_{name}"), protect, seconds, 0.0, False)
        q1, delays = radio_run(os.path.join(state, f"radio_q1_{name}"), protect, seconds, 0.10, True)
        out[name] = dict(q2_telemetry_only_no_loss=q2, q1_with_commands_10pct_loss=q1)
        rows += [dict(mode=name, command_one_way_ms=round(d, 3)) for d in delays]
        say(f"  {name} Q2 run: {q2}")
        say(f"  {name} Q1 run: {q1}")
    p, b = (out[m]["q1_with_commands_10pct_loss"] for m in ("protected", "baseline"))
    out["added_p95_ms"] = round(p["one_way_p95_ms"] - b["one_way_p95_ms"], 2)
    out["projection_pct"] = {"baseline": 54.9, "protected": 86.8}   # bandwidth_projection.py, 3 drones, one manual
    say(f"  added by protection at the 95th percentile: {out['added_p95_ms']} ms; projection was "
        f"54.9% baseline and 86.8% protected")
    with open(os.path.join(EVIDENCE, "radio_load.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["mode", "command_one_way_ms"])
        w.writeheader(); w.writerows(rows)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="shorter benchmark and radio runs (CI)")
    args = ap.parse_args()
    state = os.path.join(EVIDENCE, "state")
    shutil.rmtree(state, ignore_errors=True)
    os.makedirs(state)
    say(f"prototype v0.3; run started {time.strftime('%Y-%m-%d %H:%M:%S')}; python {platform.python_version()}; "
        f"{platform.platform()}; {platform.processor() or platform.machine()}; block size {B}")
    results = dict(
        TS1_normal=test_normal(os.path.join(state, "ts1")),
        TS2_replay=test_replay(os.path.join(state, "ts2")),
        TS3_restart_saved=test_restart(os.path.join(state, "ts3_saved"), True),
        TS3_restart_file_lost=test_restart(os.path.join(state, "ts3_lost"), False),
        TS4_altered_forged=test_altered_forged(os.path.join(state, "ts4")),
        TS6_per_drone_revocation=test_per_drone(os.path.join(state, "ts6")),
        TS7_storage_failure=test_storage_failure(os.path.join(state, "ts7")),
        TS5a_benchmark=benchmark(state, 100 if args.quick else 1000),
        TS5b_radio=radio_load(state, 6 if args.quick else 20),
    )
    with open(os.path.join(EVIDENCE, "e2e_results.json"), "w") as f:
        json.dump(results, f, indent=2)
    with open(os.path.join(EVIDENCE, "run_log.txt"), "w") as f:
        f.write("\n".join(LOG) + "\n")
    for root, _, files in os.walk(state):                     # keep the evidence free of key material
        if "keys.json" in files:
            kp = os.path.join(root, "keys.json")
            with open(kp) as f:
                records = json.load(f)
            for r in records.values():
                r["key"] = "(test key removed from evidence)"
            with open(kp, "w") as f:
                json.dump(records, f, indent=1)
    required = [k for k, v in results.items() if isinstance(v, dict) and "passed" in v]
    failed = [k for k in required if not results[k]["passed"]]
    print("\nREQUIRED TESTS:", "PASS" if not failed else "FAIL " + ", ".join(failed))
    sys.exit(0 if not failed else 1)


if __name__ == "__main__":
    main()
