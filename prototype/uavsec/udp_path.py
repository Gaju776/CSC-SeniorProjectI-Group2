"""The end-to-end path over real UDP sockets on one computer (Figure 3 of DESIGN.md).

test GCS client <-> GCS proxy <-> link emulator <-> drone proxy <-> mock autopilot

Every part runs in its own thread with its own socket. Plain MAVLink only travels
between a proxy and its local side; the link emulator only sees protected frames.
With protect=False both proxies pass frames unchanged (the plain-MAVLink baseline).
"""
import random
import select
import socket
import struct
import threading
import time

from . import mavlink_frame as mf
from .secure_link import SecureEndpoint

GCS_ID = (255, 190)
LOCALHOST = "127.0.0.1"


def udp_socket():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((LOCALHOST, 0))
    return s


class Part(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.running = True

    def stop(self):
        self.running = False
        self.join(timeout=2)


class MockAutopilot(Part):
    """Stands in for ArduPilot SITL: acts on COMMAND_LONG and answers COMMAND_ACK."""

    def __init__(self, sysid):
        super().__init__()
        self.sysid, self.sock = sysid, udp_socket()
        self.addr = self.sock.getsockname()
        self.mode = "AUTO"
        self.commands_executed = []

    def run(self):
        while self.running:
            if not select.select([self.sock], [], [], 0.05)[0]:
                continue
            data, src = self.sock.recvfrom(2048)
            if not mf.check_crc(data):
                continue
            h = mf.parse_header(data)
            if h["msgid"] != mf.MSG_ID["COMMAND_LONG"]:
                continue
            payload = data[mf.HEADER_LEN:mf.HEADER_LEN + h["len"]]
            command = struct.unpack("<H", payload[28:30])[0]
            self.commands_executed.append((time.time(), command))
            if command == 20:
                self.mode = "RTL"
            ack = mf.build_frame(mf.MSG_ID["COMMAND_ACK"], struct.pack("<HB", command, 0), h["seq"], self.sysid, 1)
            self.sock.sendto(ack, src)


class Proxy(Part):
    """GCS-side or drone-side proxy. local side = GCS client or autopilot, link side = link emulator."""

    def __init__(self, endpoint, local_peer_addr, protect=True, default_peer=None):
        super().__init__()
        self.ep, self.protect = endpoint, protect
        self.local_sock, self.link_sock = udp_socket(), udp_socket()
        self.local_addr, self.link_addr = self.local_sock.getsockname(), self.link_sock.getsockname()
        self.local_peer = local_peer_addr      # where plain frames go (None = learn from first packet)
        self.link_peer = None                  # set by the link emulator
        self.default_peer = default_peer
        self.rejected = []

    def _route(self, h, payload):
        if h["msgid"] == mf.MSG_ID["COMMAND_LONG"] and len(payload) >= 31:
            return payload[30]                 # target_system
        return self.default_peer

    def send_resync(self):
        if self.protect:
            for _, frame in self.ep.resync_frames():
                self.link_sock.sendto(frame, self.link_peer)

    def run(self):
        while self.running:
            ready = select.select([self.local_sock, self.link_sock], [], [], 0.05)[0]
            for s in ready:
                data, src = s.recvfrom(2048)
                if s is self.local_sock:
                    self.local_peer = self.local_peer or src
                    if not self.protect:
                        self.link_sock.sendto(data, self.link_peer)
                        continue
                    h = mf.parse_header(data)
                    payload = data[mf.HEADER_LEN:mf.HEADER_LEN + h["len"]]
                    out = self.ep.protect(self._route(h, payload), h["msgid"], payload, h["seq"])
                    self.link_sock.sendto(out, self.link_peer)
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
    """Forwards frames between the two proxies. Can drop frames, capture them, and inject frames."""

    def __init__(self, gcs_proxy, drone_proxy, loss=0.0, seed=1):
        super().__init__()
        self.sock_g, self.sock_d = udp_socket(), udp_socket()
        self.g_addr, self.d_addr = gcs_proxy.link_addr, drone_proxy.link_addr
        gcs_proxy.link_peer, drone_proxy.link_peer = self.sock_g.getsockname(), self.sock_d.getsockname()
        self.loss, self.rng = loss, random.Random(seed)
        self.captured = []                       # (direction, bytes)
        self.bytes_carried = 0

    def attach_drone(self, drone_proxy):
        self.d_addr = drone_proxy.link_addr
        drone_proxy.link_peer = self.sock_d.getsockname()

    def inject_to_drone(self, frame):
        self.sock_d.sendto(frame, self.d_addr)

    def run(self):
        while self.running:
            for s in select.select([self.sock_g, self.sock_d], [], [], 0.05)[0]:
                data, _ = s.recvfrom(2048)
                direction = "up" if s is self.sock_g else "down"
                self.captured.append((direction, data))
                if self.rng.random() < self.loss:
                    continue
                self.bytes_carried += len(data)
                if s is self.sock_g:
                    self.sock_d.sendto(data, self.d_addr)
                else:
                    self.sock_g.sendto(data, self.g_addr)


class TestGCS:
    """Stands in for GCS software: sends COMMAND_LONG and waits for COMMAND_ACK."""

    def __init__(self, gcs_proxy_local_addr):
        self.sock = udp_socket()
        self.proxy = gcs_proxy_local_addr
        self.seq = 0

    def send_command(self, target, command=20, timeout=1.0):
        self.seq += 1
        frame = mf.build_frame(mf.MSG_ID["COMMAND_LONG"], mf.payload_command_long(command, target), self.seq, *GCS_ID)
        t0 = time.perf_counter()
        self.sock.sendto(frame, self.proxy)
        while time.perf_counter() - t0 < timeout:
            if select.select([self.sock], [], [], 0.05)[0]:
                data, _ = self.sock.recvfrom(2048)
                h = mf.parse_header(data)
                if h["msgid"] == mf.MSG_ID["COMMAND_ACK"] and mf.check_crc(data):
                    return True, (time.perf_counter() - t0) * 1000, len(frame)
        return False, None, len(frame)
