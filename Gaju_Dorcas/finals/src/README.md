# Finals demo: secure drone-to-ground communication

A small working version of the core workflow in my DESIGN.md: a command goes from the ground station (GCS) to a drone through two proxies that encrypt it, check it, and reject replayed, altered, or forged frames. Everything runs on one computer: the GCS software and the autopilot are stand-ins, and the radio is emulated.

## Run it

Needs Python 3.9 or newer.

```
pip install -r requirements.txt
python demo.py            # all 7 steps, about 30 seconds
python demo.py --pause    # waits for Enter between steps (for presenting)
python demo.py --report   # also opens the results as a page in your browser (demo_report.html)
python demo.py --step 6   # one step only
python -m unittest discover -s tests    # 16 unit tests
```

The input is `sample_input.json`: which drones to enroll, the command to send (RETURN_TO_LAUNCH to drone 1), and the radio settings. Each step prints the input, the main action, the expected outcome, and what actually happened.

| Step | Input | Expected outcome |
| --- | --- | --- |
| 1 | Enroll drones 1, 2, 3 | Each drone gets its own random key |
| 2 | RETURN_TO_LAUNCH to drone 1 | Autopilot switches to return home and acknowledges; 45-byte command becomes 65 bytes on the link and cannot be read |
| 3 | 3 s of telemetry | Every position arrives unchanged and cannot be read on the link |
| 4 | Replayed, altered, and forged commands | All rejected and logged; the autopilot does nothing |
| 5 | Drone proxy restarts, old command replayed | Replay rejected; next command works; no counter reused |
| 6 | Counter file deleted, proxy restarts | Proxy refuses to start; after a new key, the old command fails and new ones work |
| 7 | Three drones on a 57.6 kbit/s radio, one flown by hand | Current design uses about 87-89% of the link (over the 80% target); the Semester II plan with lower telemetry rates brings it under 80% |

Step 7's Semester II plan is a preview using assumed telemetry rates, not ArduPilot's real ones.

## Files

```
demo.py               the demo (steps 1 to 7)
report.py             writes the browser page for --report
sample_input.json     example input
uavsec/               the proxies, secure link, enrollment, link emulator, stand-ins
tests/                unit tests
requirements.txt      dependencies
```
