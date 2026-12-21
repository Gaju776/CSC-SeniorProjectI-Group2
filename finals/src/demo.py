"""Finals demo: secure command and telemetry between a ground station (GCS) and drones.

    python demo.py                 run every step (about 1 minute)
    python demo.py --pause         wait for Enter between steps (for presenting live)
    python demo.py --report        also open the results as a page in your browser
    python demo.py --step 4        run one step only (1 to 7)
    python demo.py --input my.json use another input file (default: sample_input.json)

Core workflow (DESIGN.md Sections 4, 7 and 9.4):
    input   a command such as RETURN_TO_LAUNCH, sent by the GCS to one drone
    actions GCS proxy encrypts it and adds a counter -> link -> drone proxy checks the tag
            and the counter, decrypts -> autopilot
    outcome the autopilot acts once and acknowledges; replayed, altered or forged frames
            are rejected and logged; nothing readable crosses the link

Everything runs on this computer: the GCS software and autopilot are stand-ins, and the
radio is emulated. Step 7 is a preview of Semester II milestone M2.
"""
import argparse
import json
import os
import shutil
import statistics
import struct
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from uavsec import mavlink_frame as mf
from uavsec.enrollment import enroll
from uavsec.secure_link import SecureEndpoint, StartupRefused
from uavsec.udp_path import (GCS_ID, TELEMETRY, LinkEmulator, MockAutopilot, Proxy, TestGCS,
                             payload_manual_control)

COLOR = sys.stdout.isatty() and os.name != "nt" or os.environ.get("FORCE_COLOR")
def c(text, code):
    return f"\033[{code}m{text}\033[0m" if COLOR else text
GREEN, RED, BOLD, DIM, CYAN = "32", "31", "1", "2", "36"
RESULTS = []
REPORT = []       # one dict per step, for the browser page (--report)


# ------------------------------------------------------------------ printing helpers
def title(n, text):
    REPORT.append(dict(n=n, title=text, rows=[], details=[], checks=[]))
    print("\n" + c("=" * 72, DIM))
    print(c(f"STEP {n}. {text}", BOLD))
    print(c("=" * 72, DIM))


def line(label, text):
    print(f"  {c(label.ljust(10), CYAN)} {text}")
    if REPORT and label in ("INPUT", "ACTION"):
        REPORT[-1]["rows"].append((label, text))


def detail(text):
    print("             " + text)
    if REPORT:
        REPORT[-1]["details"].append(text)


def check(step, expected, observed, ok):
    line("EXPECTED", expected)
    line("OBSERVED", observed)
    print("  " + (c("MATCH: behaves as designed", GREEN) if ok else c("DIFFERENT FROM THE DESIGN", RED)))
    RESULTS.append((step, expected, ok))
    if REPORT:
        REPORT[-1]["checks"].append(dict(step=step, expected=expected, observed=observed, ok=ok))


def short_hex(b, n=24):
    return b[:n].hex(" ") + (" ..." if len(b) > n else "")


def log_lines(state_dir):
    p = os.path.join(state_dir, "events.log")
    return open(p).read().splitlines() if os.path.exists(p) else []


# ------------------------------------------------------------------ building the system
class System:
    """GCS proxy, link emulator, and one drone proxy plus mock autopilot per drone."""

    def __init__(self, root, drones, protect=True, telemetry=None, **radio):
        self.root, self.drones, self.protect = root, list(drones), protect
        self.gcs_dir = os.path.join(root, "gcs")
        if protect and not os.path.exists(os.path.join(self.gcs_dir, "keys.json")):
            for d in drones:
                enroll(self.gcs_dir, self.drone_dir(d), d)
        self.gcs_ep = SecureEndpoint(*GCS_ID, self.gcs_dir) if protect else None
        self.gcs_proxy = Proxy(self.gcs_ep, None, protect)
        self.ap, self.ep, self.proxy = {}, {}, {}
        for d in drones:
            self.ap[d] = MockAutopilot(d, (telemetry or {}).get(d))
            self.ep[d] = SecureEndpoint(d, 1, self.drone_dir(d)) if protect else None
            self.proxy[d] = Proxy(self.ep[d], self.ap[d].addr, protect, default_peer=GCS_ID[0])
            self.ap[d].proxy_addr = self.proxy[d].local_addr
        self.link = LinkEmulator(self.gcs_proxy, self.proxy, **radio)
        for part in [self.gcs_proxy, self.link, *self.ap.values(), *self.proxy.values()]:
            part.start()
        self.gcs = TestGCS(self.gcs_proxy.local_addr)

    def drone_dir(self, d):
        return os.path.join(self.root, f"drone{d}")

    def last_command_on_link(self, d):
        for direction, drone, data in reversed(self.link.captured):
            if direction == "up" and drone == d and mf.parse_header(data)["msgid"] == mf.MSG_ID["COMMAND_LONG"]:
                return data

    def restart_drone_proxy(self, d):
        self.proxy[d].stop()
        ep = SecureEndpoint(d, 1, self.drone_dir(d))          # raises StartupRefused if files are bad
        proxy = Proxy(ep, self.ap[d].addr, True, default_peer=GCS_ID[0])
        self.ap[d].proxy_addr = proxy.local_addr
        self.link.attach_drone(d, proxy)
        proxy.start()
        proxy.send_resync()
        time.sleep(0.2)
        self.ep[d], self.proxy[d] = ep, proxy

    def stop(self):
        for part in [self.gcs_proxy, self.link, *self.proxy.values(), *self.ap.values()]:
            part.stop()


# ------------------------------------------------------------------ the steps
def step1_enroll(cfg, root):
    title(1, "Enroll the drones on the ground (F1)")
    line("INPUT", f"drone IDs {cfg['drones']}")
    line("ACTION", "make a new random 256-bit key per drone; store it on both sides with fresh counters")
    sysm = System(root, cfg["drones"])
    keys = json.load(open(os.path.join(sysm.gcs_dir, "keys.json")))
    counters = json.load(open(os.path.join(sysm.gcs_dir, "counters.json")))
    for d in cfg["drones"]:
        detail(f"drone {d}: key id {counters['key_id'][str(d)]}  status {keys[str(d)]['status']}"
              f"  (the key itself is never printed)")
    ids = {counters["key_id"][str(d)] for d in cfg["drones"]}
    check(1, "every drone enrolled with its own, different key",
          f"{len(cfg['drones'])} drones enrolled, {len(ids)} different keys", len(ids) == len(cfg["drones"]))
    return sysm


def step2_command(cfg, sysm):
    cmd = cfg["command"]
    d = cmd["target_drone"]
    title(2, f"Normal command: {cmd['name']} to drone {d} (F2, C3)")
    plain = mf.build_frame(mf.MSG_ID["COMMAND_LONG"], mf.payload_command_long(cmd["mavlink_id"], d), 1, *GCS_ID)
    line("INPUT", f"{cmd['name']} (MAVLink command {cmd['mavlink_id']}) for drone {d}; plain frame {len(plain)} bytes")
    line("ACTION", "GCS proxy encrypts + adds counter -> link -> drone proxy checks and decrypts -> autopilot")
    mode_before = sysm.ap[d].mode
    ok, ms, _ = sysm.gcs.send_command(d, cmd["mavlink_id"])
    frame = sysm.last_command_on_link(d)
    detail(f"plain bytes     : {short_hex(plain)}")
    detail(f"bytes on link   : {short_hex(frame)}")
    readable = mf.payload_command_long(cmd["mavlink_id"], d)[28:31] in frame
    check(2, "autopilot switches to return home and acknowledges; 65 bytes on the link; command not readable",
          f"acknowledged={ok} in {ms:.2f} ms; mode {mode_before} -> {sysm.ap[d].mode}; "
          f"{len(frame)} bytes on link; command readable on link={readable}",
          ok and sysm.ap[d].mode == "RTL" and len(frame) == len(plain) + 20 and not readable)
    return frame


def step3_telemetry(cfg, sysm):
    d = cfg["command"]["target_drone"]
    secs = cfg["telemetry_seconds"]
    title(3, f"Telemetry from drone {d} for {secs} s (F3, C3)")
    line("INPUT", "the autopilot streams its usual messages, including its GPS position")
    line("ACTION", "drone proxy encrypts each one -> link -> GCS proxy checks and decrypts -> GCS")
    ap = sysm.ap[d]
    ap.stream_telemetry(secs)
    sysm.gcs.poll(secs + 0.5)
    sent, got = ap.sent_positions, sysm.gcs.positions.get(d, [])
    lat = sent[0][0].to_bytes(4, "little", signed=True)
    visible = any(lat in data for direction, _, data in sysm.link.captured if direction == "down")
    detail(f"first position sent    : lat {sent[0][0] / 1e7:.7f}, lon {sent[0][1] / 1e7:.7f}")
    if got:
        detail(f"first position received: lat {got[0][0] / 1e7:.7f}, lon {got[0][1] / 1e7:.7f}")
    check(3, "every position arrives unchanged; the position cannot be read on the link",
          f"{len(got)} of {len(sent)} positions identical={sent == got}; latitude visible on link={visible}",
          sent == got and len(sent) > 0 and not visible)


def step4_attacks(cfg, sysm, recorded):
    d = cfg["command"]["target_drone"]
    title(4, f"Attacks on drone {d}: replay, altered frame, wrong key (C1, C2, F5)")
    ap = sysm.ap[d]
    before = len(ap.commands_executed)
    line("INPUT", "an attacker resends the command recorded in step 2")
    sysm.link.inject_to_drone(d, recorded)
    time.sleep(0.3)
    line("INPUT", "an attacker changes one bit of a captured command and sends it")
    sysm.link.hold_next_uplink_command = True          # intercept a fresh command before it arrives
    sysm.gcs.send_command(d, timeout=0.3)
    altered = bytearray(sysm.link.held)
    altered[20] ^= 0x01
    sysm.link.inject_to_drone(d, bytes(altered))
    line("INPUT", "an attacker who does not have the key makes its own command")
    other = os.path.join(sysm.root, "attacker")
    enroll(os.path.join(other, "gcs"), os.path.join(other, "d"), d)
    forger = SecureEndpoint(*GCS_ID, os.path.join(other, "gcs"))
    forger.send[d]["next"] = 5000
    sysm.link.inject_to_drone(d, forger.protect(d, mf.MSG_ID["COMMAND_LONG"], mf.payload_command_long(20, d)))
    time.sleep(0.3)
    executed = len(ap.commands_executed) - before
    log = log_lines(sysm.drone_dir(d))[-3:]
    detail("drone event log:")
    for l in log:
        detail("  " + l)
    ok_after, _, _ = sysm.gcs.send_command(d)
    check(4, "all three rejected (REPLAYED, AUTH_FAILED, AUTH_FAILED); autopilot does nothing; next real command works",
          f"autopilot acted {executed} times; next real command acknowledged={ok_after}",
          executed == 0 and ok_after and [l.split()[-1] for l in log] == ["REPLAYED", "AUTH_FAILED", "AUTH_FAILED"])


def step5_restart(cfg, sysm):
    d = cfg["command"]["target_drone"]
    title(5, f"Drone {d}'s proxy restarts (scenario S2, rule D3)")
    for _ in range(3):
        sysm.gcs.send_command(d)
    recorded = sysm.last_command_on_link(d)
    counter = int.from_bytes(recorded[10:14], "little")
    line("INPUT", f"attacker records the command with counter {counter}; drone {d}'s proxy restarts from its saved files")
    line("ACTION", "drone proxy reloads counters.json, sends RESYNC; attacker replays the recorded command")
    used_before = {x for _, x in sysm.ep[d].sent_counters}
    sysm.restart_drone_proxy(d)
    before = len(sysm.ap[d].commands_executed)
    sysm.link.inject_to_drone(d, recorded)
    time.sleep(0.3)
    replayed = len(sysm.ap[d].commands_executed) > before
    ok_after, _, _ = sysm.gcs.send_command(d)
    others = [sysm.gcs.send_command(x)[0] for x in sysm.drones if x != d]
    reused = used_before & {x for _, x in sysm.ep[d].sent_counters}
    detail(f"GCS jumped to counter {sysm.gcs_ep.send[d]['next']} after RESYNC; "
          f"drone floor {sysm.ep[d].recv[GCS_ID[0]]['floor']}")
    check(5, "replay rejected; next real command works; no counter reused; other drones unaffected",
          f"replay executed={replayed}; next command acknowledged={ok_after}; counters reused={sorted(reused)}; "
          f"other drones acknowledged={others}",
          not replayed and ok_after and not reused and all(others))


def step6_lost_file(cfg, sysm):
    d = cfg["command"]["target_drone"]
    title(6, f"Drone {d} loses its counter file, then recovers (scenario S5, rule D6)")
    sysm.gcs.send_command(d)
    recorded = sysm.last_command_on_link(d)
    line("INPUT", f"drone {d}'s counters.json is deleted, then its proxy restarts")
    sysm.proxy[d].stop()
    os.remove(os.path.join(sysm.drone_dir(d), "counters.json"))
    refused = None
    try:
        sysm.restart_drone_proxy(d)
    except StartupRefused as e:
        refused = str(e)
    detail(f"startup: {'REFUSED, ' + refused if refused else 'started'}")
    line("ACTION", f"operator re-keys drone {d} on the ground (enroll.py --replace); GCS reloads; proxy starts")
    enroll(sysm.gcs_dir, sysm.drone_dir(d), d, replace=True)
    sysm.gcs_ep.reload_peer(d)
    sysm.restart_drone_proxy(d)
    before = len(sysm.ap[d].commands_executed)
    sysm.link.inject_to_drone(d, recorded)                 # old frame, old key
    time.sleep(0.3)
    replayed = len(sysm.ap[d].commands_executed) > before
    ok_after, _, _ = sysm.gcs.send_command(d)
    detail("drone event log:")
    for l in log_lines(sysm.drone_dir(d))[-2:]:
        detail("  " + l)
    check(6, "proxy refuses to start; after a new key the old command fails and new commands work",
          f"startup refused={refused}; old command executed={replayed}; next command acknowledged={ok_after}",
          refused == "COUNTER_FILE_MISSING" and not replayed and ok_after)


def radio_run(root, protect, cfg, telemetry):
    r = cfg["radio"]
    sysm = System(root, cfg["drones"], protect, telemetry, rate_bps=r["bits_per_second"])
    for d in cfg["drones"]:
        sysm.ap[d].stream_telemetry(r["seconds_per_run"])
    t0 = time.perf_counter()
    next_hb = next_mc = next_cmd = t0
    i = 0
    while time.perf_counter() - t0 < r["seconds_per_run"]:
        now = time.perf_counter()
        if now >= next_hb:
            sysm.gcs.send(mf.MSG_ID["HEARTBEAT"], mf.payload_of_length(9)); next_hb += 1.0
        if now >= next_mc:
            i += 1
            sysm.gcs.send(mf.MSG_ID["MANUAL_CONTROL"], payload_manual_control(r["hand_flown_drone"], i)); next_mc += 0.05
        if now >= next_cmd:
            sysm.gcs.send_command_nowait(cfg["command"]["target_drone"]); next_cmd += 1.0
        sysm.gcs.poll(0.002)
    sysm.gcs.poll(0.8)
    sysm.stop()
    secs = sorted(sysm.link.per_second.items())[1:-1]
    use = statistics.mean(100 * b / (r["bits_per_second"] / 10) for _, b in secs)
    done = {seq: t for t, _, seq in sysm.ap[cfg["command"]["target_drone"]].commands_executed}
    delays = [(done[s] - t) * 1000 for s, t in sysm.gcs.sent_at.items() if s in done]
    return use, statistics.median(delays) if delays else float("nan")


def step7_radio(cfg, root):
    r = cfg["radio"]
    title(7, f"Three drones on one {r['bits_per_second'] // 1000}.{r['bits_per_second'] % 1000 // 100} kbit/s radio; "
             f"drone {r['hand_flown_drone']} flown by hand (Q2)")
    line("INPUT", f"each drone streams telemetry; drone {r['hand_flown_drone']} gets 20 stick messages per second; "
                  f"{r['seconds_per_run']} s per run")
    plan = {d: [tuple(x) for x in cfg["semester2_plan"]["autonomous_drone_rates"]]
            for d in cfg["drones"] if d != r["hand_flown_drone"]}
    runs = [("plain MAVLink (baseline)", False, None),
            ("protected, current design", True, None),
            ("protected, Semester II plan", True, plan)]
    out = {}
    for name, protect, tel in runs:
        print(f"             running: {name} ...", flush=True)
        out[name] = radio_run(os.path.join(root, name.split()[0] + str(len(out))), protect, cfg, tel)
    print()
    detail(f"{'run':30} {'link use':>9}   (target: below 80%)")
    for name, (use, ms) in out.items():
        detail(f"{name:30} {use:8.1f}%")
    REPORT[-1]["bars"] = [(name, round(use, 1)) for name, (use, ms) in out.items()]
    cur, new = out["protected, current design"][0], out["protected, Semester II plan"][0]
    check("7a", "current design: about 87-89% link use, above the 80% target (DESIGN.md Section 10.4; a little more here because one command per second is also sent)",
          f"{cur:.1f}%", 80 < cur < 95)
    print("  " + c("Semester II preview, milestone M2:", BOLD) + " " + cfg["semester2_plan"]["note"])
    check("7b", "Semester II plan brings link use below 80% while keeping protection",
          f"{new:.1f}%", new < 80)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", default=os.path.join(HERE, "sample_input.json"))
    ap.add_argument("--pause", action="store_true", help="wait for Enter between steps")
    ap.add_argument("--report", action="store_true", help="also show the results as a page in your browser")
    ap.add_argument("--step", type=int, choices=range(1, 8), help="run only this step (steps 2 to 6 run step 1 first)")
    args = ap.parse_args()
    cfg = json.load(open(args.input))
    root = tempfile.mkdtemp(prefix="uav_demo_")
    pause = (lambda: input(c("\n  press Enter for the next step ", DIM))) if args.pause else (lambda: None)
    want = (lambda n: args.step in (None, n))
    print(c("Secure drone-to-ground communication: finals demo", BOLD))
    print(f"input file: {os.path.basename(args.input)}   working folder: {root}")
    try:
        if args.step != 7:
            sysm = step1_enroll(cfg, os.path.join(root, "main")); pause()
            recorded = None
            if want(2) or want(4):
                recorded = step2_command(cfg, sysm); pause()
            if want(3):
                step3_telemetry(cfg, sysm); pause()
            if want(4):
                step4_attacks(cfg, sysm, recorded); pause()
            if want(5):
                step5_restart(cfg, sysm); pause()
            if want(6):
                step6_lost_file(cfg, sysm); pause()
            sysm.stop()
        if want(7):
            step7_radio(cfg, os.path.join(root, "radio"))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    print("\n" + c("=" * 72, DIM))
    print(c("SUMMARY: expected vs observed", BOLD))
    for step, expected, ok in RESULTS:
        print(f"  step {str(step):3} {c('MATCH', GREEN) if ok else c('DIFFERENT', RED)}  {expected}")
    print(c("\nLimits: one computer, stand-in GCS and autopilot, emulated radio. Not a real drone.", DIM))
    if args.report:
        from report import write_report
        path = write_report(REPORT, cfg, os.path.join(HERE, "demo_report.html"))
        print(f"\nReport written to {path}; opening it in your browser.")
        import webbrowser
        webbrowser.open("file:///" + path.replace(os.sep, "/").lstrip("/"))
    sys.exit(0 if all(ok for _, _, ok in RESULTS) else 1)


if __name__ == "__main__":
    main()
