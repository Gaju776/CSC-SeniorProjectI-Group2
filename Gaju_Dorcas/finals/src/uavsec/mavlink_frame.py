"""Minimal MAVLink 2 framing, written from the MAVLink serialization spec.

Only what the experiment needs: build a frame, parse it, and compute the
X.25 CRC with the per-message CRC_EXTRA byte. Payloads are passed in as bytes.

Frame layout (MAVLink 2):
    STX(0xFD) LEN INCOMPAT COMPAT SEQ SYSID COMPID MSGID(3)  PAYLOAD  CRC(2)  [SIGNATURE(13)]
    |------------------ 10-byte header -----------------|
"""
import struct

STX_V2 = 0xFD
HEADER_LEN = 10
CRC_LEN = 2
INCOMPAT_SIGNED = 0x01

# Message id -> (name, base payload length in bytes, CRC_EXTRA)
# Base lengths are the non-extension fields of the MAVLink common message set.
MESSAGES = {
    0:   ("HEARTBEAT", 9, 50),
    1:   ("SYS_STATUS", 31, 124),
    24:  ("GPS_RAW_INT", 30, 24),
    30:  ("ATTITUDE", 28, 39),
    33:  ("GLOBAL_POSITION_INT", 28, 104),
    69:  ("MANUAL_CONTROL", 11, 243),
    74:  ("VFR_HUD", 20, 20),
    76:  ("COMMAND_LONG", 33, 152),
    77:  ("COMMAND_ACK", 3, 143),
}
MSG_ID = {name: mid for mid, (name, _, _) in MESSAGES.items()}


def x25_crc(data: bytes, crc: int = 0xFFFF) -> int:
    for b in data:
        tmp = b ^ (crc & 0xFF)
        tmp = (tmp ^ (tmp << 4)) & 0xFF
        crc = ((crc >> 8) ^ (tmp << 8) ^ (tmp << 3) ^ (tmp >> 4)) & 0xFFFF
    return crc


def build_header(payload_len, seq, sysid, compid, msgid, incompat=0, compat=0) -> bytes:
    return struct.pack("<BBBBBBB", STX_V2, payload_len, incompat, compat,
                       seq & 0xFF, sysid, compid) + struct.pack("<I", msgid)[:3]


def build_frame(msgid, payload: bytes, seq=0, sysid=1, compid=1, incompat=0) -> bytes:
    """Return header + payload + CRC (no signature)."""
    header = build_header(len(payload), seq, sysid, compid, msgid, incompat)
    crc = x25_crc(header[1:] + payload)
    crc = x25_crc(bytes([MESSAGES[msgid][2]]), crc)
    return header + payload + struct.pack("<H", crc)


def parse_header(frame: bytes):
    if len(frame) < HEADER_LEN or frame[0] != STX_V2:
        raise ValueError("not a MAVLink 2 frame")
    plen, incompat, compat, seq, sysid, compid = frame[1:7]
    msgid = int.from_bytes(frame[7:10], "little")
    return dict(len=plen, incompat=incompat, compat=compat, seq=seq,
                sysid=sysid, compid=compid, msgid=msgid)


def check_crc(frame: bytes) -> bool:
    h = parse_header(frame)
    end = HEADER_LEN + h["len"]
    crc = x25_crc(frame[1:end])
    crc = x25_crc(bytes([MESSAGES[h["msgid"]][2]]), crc)
    return frame[end:end + 2] == struct.pack("<H", crc)


# ---- Example payloads with realistic field values (packed per the spec field order) ----

def payload_command_long(command=20, target_sys=2, target_comp=1):
    """COMMAND_LONG. command 20 = MAV_CMD_NAV_RETURN_TO_LAUNCH."""
    return struct.pack("<7fHBBB", 0, 0, 0, 0, 0, 0, 0, command, target_sys, target_comp, 0)


def payload_global_position(lat_e7=407831200, lon_e7=-739652400, alt_mm=60000):
    """GLOBAL_POSITION_INT near Central Park, New York (synthetic test value)."""
    return struct.pack("<IiiiihhhH", 123456, lat_e7, lon_e7, alt_mm, 45000, 120, -35, 0, 9000)


def payload_of_length(n: int) -> bytes:
    return bytes((i * 37 + 11) & 0xFF for i in range(n))
