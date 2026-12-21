"""The end-to-end path over real UDP sockets on one computer (Figure 3 of DESIGN.md).

test GCS client <-> GCS proxy <-> link emulator <-> drone proxy <-> mock autopilot   (one per drone)

Every part runs in its own thread with its own socket. Plain MAVLink only travels
between a proxy and its local side; the link emulator only sees protected frames.
With protect=False both proxies pass frames unchanged (the plain-MAVLink baseline).

v0.3: several drones, each on its own channel of the link emulator; the emulator can
model one shared radio (bandwidth limit, delay, loss) and counts the bytes it carries;
the mock autopilot can stream telemetry; the test client can stream manual control.
"""
import heapq
import random
import select
import socket
import struct
import threading
import time

from . import mavlink_frame as mf
from .secure_link import LinkError

GCS_ID = (255, 190)
LOCALHOST = "127.0.0.1"

# Telemetry mix per drone (message, rate per second): same assumed mix as bandwidth_projection.py
TELEMETRY = [("HEARTBEAT", 1), ("SYS_STATUS", 2), ("GPS_RAW_INT", 2),
             ("GLOBAL_POSITION_INT", 4), ("ATTITUDE", 10), ("VFR_HUD", 4)]


def udp_socket():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
    s.bind((LOCALHOST, 0))
    return s


class Part(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.running = True

    def stop(self):
        self.running = False
        self.join(timeout=2)


def telemetry_payload(name, i):
    if name == "GLOBAL_POSITION_INT":
        return mf.payload_global_position(lat_e7=407831200 + i, lon_e7=-739652400 - i)
    return mf.payload_of_length(mf.MESSAGES[mf.MSG_ID[name]][1])


class MockAutopilot(Part):
    """Stands in for ArduPilot SITL: acts on COMMAND_LONG, answers COMMAND_ACK, can stream telemetry."""

    def __init__(self, sysid, telemetry=None):
        super().__init__()
        self.telemetry = telemetry or TELEMETRY      # (message, rate per second) this drone streams
        self.sysid, self.sock = sysid, udp_socket()
        self.addr = self.sock.getsockname()
        self.mode = "AUTO"
        self.commands_executed = []          # (perf_counter time, command, client seq)
        self.proxy_addr = None
        self.telemetry_until = 0
        self.sent_positions = []             # (lat, lon) of every GLOBAL_POSITION_INT sent
        self.manual_received = 0

    def stream_telemetry(self, seconds):
        self.telemetry_until = time.perf_counter() + seconds

    def _telemetry(self, now, due, seq):
        for i, (name, rate) in enumerate(self.telemetry):
            while due[i] <= now:
                n = len(self.sent_positions)
                payload = telemetry_payload(name, n)
                if name == "GLOBAL_POSITION_INT":
                    self.sent_positions.append(struct.unpack("<ii", payload[4:12]))
                seq[0] += 1
                self.sock.sendto(mf.build_frame(mf.MSG_ID[name], payload, seq[0], self.sysid, 1), self.proxy_addr)
                due[i] += 1.0 / rate

    def run(self):
        due, seq = None, [0]
        while self.running:
            now = time.perf_counter()
            if now < self.telemetry_until and self.proxy_addr:
                due = due or [now] * len(self.telemetry)
                self._telemetry(now, due, seq)
            else:
                due = None
            if not select.select([self.sock], [], [], 0.005)[0]:
                continue
            data, src = self.sock.recvfrom(2048)
            self.proxy_addr = self.proxy_addr or src
            if not mf.check_crc(data):
                continue
            h = mf.parse_header(data)
            if h["msgid"] == mf.MSG_ID["MANUAL_CONTROL"]:
                self.manual_received += 1
            if h["msgid"] != mf.MSG_ID["COMMAND_LONG"]:
                continue
            payload = data[mf.HEADER_LEN:mf.HEADER_LEN + h["len"]]
            command = struct.unpack("<H", payload[28:30])[0]
            self.commands_executed.append((time.perf_counter(), command, h["seq"]))
            if command == 20:
                self.mode = "RTL"
            ack = mf.build_frame(mf.MSG_ID["COMMAND_ACK"], struct.pack("<HB", command, 0), h["seq"], self.sysid, 1)
            self.sock.sendto(ack, src)


class Proxy(Part):
    """GCS-side or drone-side proxy. local side = GCS client or autopilot, link side = link emulator.
    link_peers: {peer sysid: emulator address for that drone's channel}."""

    def __init__(self, endpoint, local_peer_addr, protect=True, default_peer=None):
        super().__init__()
        self.ep, self.protect = endpoint, protect
        self.local_sock, self.link_sock = udp_socket(), udp_socket()
        self.local_addr, self.link_addr = self.local_sock.getsockname(), self.link_sock.getsockname()
        self.local_peer = local_peer_addr      # where plain frames go (None = learn from first packet)
        self.link_peers = {}                   # set by the link emulator
        self.default_peer = default_peer
        self.rejected = []
        self.send_errors = []

    def _targets(self, h, payload):
        """Which drone(s) a frame from the local side goes to."""
        if self.default_peer is not None:
            return [self.default_peer]                              # drone side: always the GCS
        if h["msgid"] == mf.MSG_ID["COMMAND_LONG"] and len(payload) >= 31:
            return [payload[30]]                                    # target_system
        if h["msgid"] == mf.MSG_ID["MANUAL_CONTROL"] and len(payload) >= 11:
            return [payload[10]]                                    # target
        return list(self.link_peers)                                # broadcast, e.g. GCS heartbeat

    def send_resync(self):
        if self.protect:
            for peer, frame in self.ep.resync_frames():
                self.link_sock.sendto(frame, self.link_peers[peer])

    def run(self):
        while self.running:
            ready = select.select([self.local_sock, self.link_sock], [], [], 0.02)[0]
            for s in ready:
                data, src = s.recvfrom(2048)
                if s is self.local_sock:
                    self.local_peer = self.local_peer or src
                    h = mf.parse_header(data)
                    payload = data[mf.HEADER_LEN:mf.HEADER_LEN + h["len"]]
                    for peer in self._targets(h, payload):
                        if peer not in self.link_peers:
                            continue
                        if not self.protect:
                            self.link_sock.sendto(data, self.link_peers[peer])
                            continue
                        try:
                            out = self.ep.protect(peer, h["msgid"], payload, h["seq"])
                        except LinkError as e:
                            self.send_errors.append(str(e))                 # logged; nothing sent
                            continue
                        self.link_sock.sendto(out, self.link_peers[peer])
                else:
                    if not self.protect:
                        if self.local_peer:
                            self.local_sock.sendto(data, self.local_peer)
                        continue
                    ok, reason, sender, msgid, plain, seq = self.ep.accept(data)
                    if not ok:
                        self.rejected.append(reason)
                    elif reason == "ok" and self.local_peer:
                        hdr = mf.parse_header(data)
                        self.local_sock.sendto(mf.build_frame(msgid, plain, seq, hdr["sysid"], hdr["compid"]), self.local_peer)


class LinkEmulator(Part):
    """Stands in for the radio. One channel per drone (so frames reach only their drone), all
    sharing one capacity when rate_bps is set. Can drop, delay, capture, hold, and inject frames.

    rate_bps: shared radio rate (10 bits per byte on a serial link); None = no limit.
    delay_ms: fixed one-way delay added to every frame. loss: chance each frame is dropped."""

    def __init__(self, gcs_proxy, drone_proxies, loss=0.0, seed=1, rate_bps=None, delay_ms=0.0):
        super().__init__()
        self.gcs_proxy = gcs_proxy
        self.loss, self.rng, self.rate, self.delay = loss, random.Random(seed), rate_bps, delay_ms / 1000
        self.sock_g, self.sock_d, self.d_addr = {}, {}, {}
        for d, proxy in drone_proxies.items():
            self.sock_g[d], self.sock_d[d] = udp_socket(), udp_socket()
            gcs_proxy.link_peers[d] = self.sock_g[d].getsockname()
            self.attach_drone(d, proxy)
        self.captured = []                       # (direction, drone, bytes)
        self.bytes_carried = 0
        self.per_second = {}                     # second -> bytes delivered in that second
        self.hold_next_uplink_command = False
        self.held = None
        self.queue, self.busy_until, self.n = [], 0.0, 0

    def attach_drone(self, d, drone_proxy):
        self.d_addr[d] = drone_proxy.link_addr
        drone_proxy.link_peers = {GCS_ID[0]: self.sock_d[d].getsockname()}

    def inject_to_drone(self, d, frame):
        self.sock_d[d].sendto(frame, self.d_addr[d])

    def _schedule(self, sock, data, dest, now, deliver=True):
        if self.rate:
            start = max(now, self.busy_until)
            self.busy_until = start + len(data) * 10 / self.rate      # one shared radio
            due = self.busy_until + self.delay
        else:
            due = now + self.delay
        self.n += 1
        heapq.heappush(self.queue, (due, self.n, sock, data, dest if deliver else None))

    def run(self):
        t0 = time.perf_counter()
        socks = list(self.sock_g.values()) + list(self.sock_d.values())
        owner = {s: ("up", d) for d, s in self.sock_g.items()}
        owner.update({s: ("down", d) for d, s in self.sock_d.items()})
        while self.running:
            now = time.perf_counter()
            while self.queue and self.queue[0][0] <= now:
                due, _, sock, data, dest = heapq.heappop(self.queue)
                if dest is not None:                                     # a lost frame still used airtime
                    sock.sendto(data, dest)
                self.bytes_carried += len(data)
                sec = int(due - t0)
                self.per_second[sec] = self.per_second.get(sec, 0) + len(data)
            wait = min(0.02, max(0.0, self.queue[0][0] - now)) if self.queue else 0.02
            for s in select.select(socks, [], [], wait)[0]:
                data, _ = s.recvfrom(2048)
                direction, d = owner[s]
                self.captured.append((direction, d, data))
                if (direction == "up" and self.hold_next_uplink_command
                        and mf.parse_header(data)["msgid"] == mf.MSG_ID["COMMAND_LONG"]):
                    self.held, self.hold_next_uplink_command = data, False     # attacker intercepts it
                    continue
                deliver = self.rng.random() >= self.loss
                if direction == "up":
                    self._schedule(self.sock_d[d], data, self.d_addr[d], time.perf_counter(), deliver)
                else:
                    self._schedule(self.sock_g[d], data, self.gcs_proxy.link_addr, time.perf_counter(), deliver)


class TestGCS:
    """Stands in for GCS software: sends COMMAND_LONG and waits for COMMAND_ACK; collects telemetry."""

    def __init__(self, gcs_proxy_local_addr):
        self.sock = udp_socket()
        self.proxy = gcs_proxy_local_addr
        self.seq = 0
        self.other_seq = 0                   # separate sequence for streamed messages
        self.positions = {}                  # drone -> list of (lat, lon) received
        self.sent_at = {}                    # seq -> perf_counter time the command was sent

    def _handle(self, data):
        h = mf.parse_header(data)
        if h["msgid"] == mf.MSG_ID["GLOBAL_POSITION_INT"] and mf.check_crc(data):
            p = data[mf.HEADER_LEN:mf.HEADER_LEN + h["len"]]
            self.positions.setdefault(h["sysid"], []).append(struct.unpack("<ii", p[4:12]))
        return h

    def poll(self, seconds=0.0):
        end = time.perf_counter() + seconds
        while True:
            r = select.select([self.sock], [], [], max(0.0, end - time.perf_counter()))[0]
            if not r:
                return
            self._handle(self.sock.recvfrom(2048)[0])

    def send(self, msgid, payload):
        self.other_seq = (self.other_seq + 1) % 256
        self.sock.sendto(mf.build_frame(msgid, payload, self.other_seq, *GCS_ID), self.proxy)

    def send_command_nowait(self, target, command=20):
        self.seq = (self.seq + 1) % 256
        self.sent_at[self.seq] = time.perf_counter()
        self.sock.sendto(mf.build_frame(mf.MSG_ID["COMMAND_LONG"], mf.payload_command_long(command, target),
                                        self.seq, *GCS_ID), self.proxy)

    def send_command(self, target, command=20, timeout=1.0):
        self.seq = (self.seq + 1) % 256
        frame = mf.build_frame(mf.MSG_ID["COMMAND_LONG"], mf.payload_command_long(command, target), self.seq, *GCS_ID)
        t0 = time.perf_counter()
        self.sent_at[self.seq] = t0
        self.sock.sendto(frame, self.proxy)
        while time.perf_counter() - t0 < timeout:
            if select.select([self.sock], [], [], 0.02)[0]:
                data, _ = self.sock.recvfrom(2048)
                h = self._handle(data)
                if (h["msgid"] == mf.MSG_ID["COMMAND_ACK"] and h["sysid"] == target and h["seq"] == self.seq
                        and mf.check_crc(data)):
                    return True, (time.perf_counter() - t0) * 1000, len(frame)
        return False, None, len(frame)


def payload_manual_control(target, i):
    """MANUAL_CONTROL: x, y, z, r (int16), buttons (uint16), target (uint8)."""
    return struct.pack("<hhhhHB", (i * 37) % 1000, 0, 500, 0, 0, target)
