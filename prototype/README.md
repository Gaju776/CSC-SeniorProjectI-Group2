# uavsec prototype

Code for my project on protecting MAVLink messages between a ground control station (GCS) and drones. It has two parts: a working end-to-end path with the selected design, and the earlier tests that compared three options on a simulated radio link:

- **A. No protection:** plain MAVLink 2 (the baseline)
- **B. MAVLink 2 signing:** the 13-byte signature that ArduPilot and PX4 already support
- **C. Encryption layer:** each message is encrypted with ChaCha20-Poly1305 or AES-GCM, with a 4-byte counter to catch replayed messages. There are two versions: a strict counter, and a 64-message window that also accepts packets that arrive a little late.

The end-to-end path uses a mock autopilot and a test GCS client instead of real ArduPilot and GCS software, which are not connected yet.

## What you need

- Python 3.9 or newer
- The packages in `requirements.txt` (`cryptography` and `matplotlib`)

## Setup

Open a terminal in this folder (the one with this README).

**Windows (Command Prompt or PowerShell):**

```
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

**Mac or Linux:**

```
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

The virtual environment is optional, but it keeps these packages separate from the rest of your computer.

## Running the end-to-end path

This runs the whole path over real network sockets on one computer: a test GCS client, the GCS-side proxy, a link emulator, the drone-side proxy, and a mock autopilot.

```
python run_end_to_end.py
```

It takes about 30 seconds and runs three things:

- **TS1 normal operation:** the client sends "return to launch" to drone 1 and waits for the acknowledgment.
- **TS3 drone proxy restart:** the drone proxy restarts, an attacker replays a recorded command, and the next real command is sent. It runs twice: once with the saved counter file (should pass) and once with the file deleted (expected to fail, to show why the file is needed).
- **TS5 benchmark:** 1,000 commands with protection and 1,000 without, measuring the time from sending a command to receiving its acknowledgment.

Results go to `evidence/`: `run_log.txt`, `e2e_results.json`, `benchmark.csv`, and each proxy's `counters.json` and `events.log` under `evidence/state/`. Use `--quick` for 100 benchmark commands instead of 1,000.

## Unit tests

```
python -m unittest discover -s tests -v
```

Nine tests of the secure link: valid command, replay, altered frame, wrong key, late packet, replay after restart, no counter reuse after restart, RESYNC, and one counter-file write per 256 messages. The same tests and the quick end-to-end run run automatically on GitHub (`.github/workflows/ci.yml`) every time code is pushed.

## Running the comparison tests from November

Run these three commands from this folder. On Mac or Linux, use `python3` if `python` does not work.

```
python run_security_tests.py
python run_benchmarks.py
python bandwidth_projection.py
```

| Command | What it does | How long | Output in `results/` |
| --- | --- | --- | --- |
| `run_security_tests.py` | Runs tests T1 to T9 (normal command, altered command, wrong key, replay, reading captured data, wrong drone, 10% packet loss, late packets, replay after a restart) against each option | A few seconds | `security_tests.csv` |
| `run_benchmarks.py` | Measures packet sizes and the time to protect and check one message | About a minute (longer on a slow computer) | `overhead.csv`, `processing_time.csv`, `crypto_time.csv`, `environment.txt` |
| `bandwidth_projection.py` | Works out how much of a 57.6 kbit/s radio 1 to 10 drones would use with each option, and draws the chart | A few seconds | `bandwidth.csv`, `link_use.png` |

Each script prints its results in the terminal as well as saving them. Running a script again overwrites its files in `results/`.

## What you should see

`run_security_tests.py` prints one line per test and option, for example:

```
T4  B. MAVLink 2 signing                       PASS  replayed (old timestamp)
T8  C1. AEAD, strict counter                   FAIL  47 of 1000 delivered valid messages rejected (5% arrive late)
T8  C2. AEAD, 64-message window                PASS  0 of 1000 delivered valid messages rejected (5% arrive late)
T9  C2. AEAD, replay state kept in memory only FAIL  old command accepted after restart
T9  C2. AEAD, replay state saved               PASS  replayed (old counter)
```

The security tests and the bandwidth numbers use a fixed random seed, so they come out the same every time. The timing numbers from `run_benchmarks.py` change a little between runs and between computers.

## Files

```
uavsec/mavlink_frame.py    builds and reads MAVLink 2 packets (header, payload, CRC)
uavsec/secure_link.py      the selected design: keys, counter blocks, replay window, RESYNC
uavsec/udp_path.py         proxies, link emulator, mock autopilot, test GCS client
uavsec/protection.py       the three options compared in November: Plain, Signing, AEADWrapper
run_end_to_end.py          TS1, TS3 and the TS5 benchmark on the end-to-end path
tests/                     unit tests (also run by CI)
evidence/                  output of the last end-to-end run
run_security_tests.py      tests T1 to T9
run_benchmarks.py          packet sizes and timing
bandwidth_projection.py    link use for 1 to 10 drones, and the chart
results/                   output from the last run
```

## Limits

- I wrote the MAVLink packet code myself from the MAVLink specification, because the official `pymavlink` library was not available when I started. It covers only what these tests need.
- The radio link is simulated inside the program. Packet loss and late packets are modeled; real radio timing and interference are not.
- Timing measures only the computer it runs on. A flight controller is much slower, so the numbers are only useful for comparing the options with each other.
- Ascon is not included because no Ascon library was available. When the nonce is rebuilt from the counter, it adds the same number of bytes as the other ciphers.
- The bandwidth numbers assume a telemetry rate of 24 messages per second per drone, and that all drones share one radio channel, which is the worst case.
