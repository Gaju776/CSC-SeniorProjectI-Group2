"""Enroll, re-key, or revoke a drone on the ground.

    python enroll.py --gcs state/gcs --drone state/drone1 --id 1            first enrollment
    python enroll.py --gcs state/gcs --drone state/drone1 --id 1 --replace  new key (rotation or recovery)
    python enroll.py --gcs state/gcs --id 2 --revoke                        cut off a lost drone
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from uavsec.enrollment import enroll, revoke, EnrollmentError

ap = argparse.ArgumentParser()
ap.add_argument("--gcs", required=True, help="GCS proxy state folder")
ap.add_argument("--drone", help="drone proxy state folder (not needed for --revoke)")
ap.add_argument("--id", type=int, required=True, help="drone system ID")
ap.add_argument("--replace", action="store_true", help="re-key a drone that is already enrolled")
ap.add_argument("--revoke", action="store_true", help="revoke this drone's key at the GCS")
a = ap.parse_args()
try:
    if a.revoke:
        revoke(a.gcs, a.id)
        print(f"drone {a.id} revoked; restart or reload the GCS proxy")
    else:
        if not a.drone:
            ap.error("--drone is required to enroll")
        kid = enroll(a.gcs, a.drone, a.id, replace=a.replace)
        print(f"drone {a.id} enrolled, key id {kid}; restart both proxies")
except EnrollmentError as e:
    sys.exit(f"refused: {e}")
