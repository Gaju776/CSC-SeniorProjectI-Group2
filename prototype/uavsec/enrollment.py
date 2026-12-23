"""Enrollment on the ground (requirement F1, record R1, rules D1 and D2).

enroll()  creates a new random key for one drone and writes it to both sides:
          the GCS state folder (peer = drone ID) and the drone's state folder (peer = GCS ID).
          It also writes a fresh counters.json entry tied to that key, so the proxies can start.
          With replace=True it re-keys a drone that is already enrolled (rotation, or recovery
          after a lost counter file). The old key stops working at once.
revoke()  marks a drone's key revoked at the GCS (a lost or captured drone). Its frames are
          then rejected as REVOKED and the GCS refuses to send to it. Other drones are unaffected.

Keys are only ever written on the ground, over a cable or in person (assumption A7).
"""
import datetime
import json
import os

from .secure_link import CounterStore, key_id, write_json_atomically

GCS_SYSID = 255


class EnrollmentError(Exception):
    pass


def _read(path, empty):
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return empty


def _set_peer(state_dir, peer, key, status="active"):
    os.makedirs(state_dir, exist_ok=True)
    kpath = os.path.join(state_dir, "keys.json")
    keys = _read(kpath, {})
    keys[str(peer)] = dict(key=key.hex(), cipher="chacha20poly1305",
                           enrolled_on=datetime.date.today().isoformat(), status=status)
    write_json_atomically(kpath, keys, mode=0o600)          # readable only by the operator account
    cpath = os.path.join(state_dir, "counters.json")
    counters = _read(cpath, {f: {} for f in CounterStore.FIELDS})
    counters["key_id"][str(peer)] = key_id(key)
    counters["reserved_until"][str(peer)] = 0               # safe: counters restart only with a new key
    counters["restart_floor"][str(peer)] = 0
    write_json_atomically(cpath, counters)


def enroll(gcs_dir, drone_dir, drone_id, replace=False, gcs_id=GCS_SYSID, random_bytes=os.urandom):
    existing = _read(os.path.join(gcs_dir, "keys.json"), {})
    if str(drone_id) in existing and existing[str(drone_id)]["status"] == "active" and not replace:
        raise EnrollmentError(f"drone {drone_id} is already enrolled (use replace=True to re-key)")   # D1
    key = random_bytes(32)                                                                         # D2
    _set_peer(gcs_dir, drone_id, key)
    _set_peer(drone_dir, gcs_id, key)
    return key_id(key)


def revoke(gcs_dir, drone_id):
    kpath = os.path.join(gcs_dir, "keys.json")
    keys = _read(kpath, {})
    if str(drone_id) not in keys:
        raise EnrollmentError(f"drone {drone_id} is not enrolled")
    keys[str(drone_id)]["status"] = "revoked"
    keys[str(drone_id)]["key"] = "00" * 32                   # the key itself is erased
    write_json_atomically(kpath, keys, mode=0o600)
