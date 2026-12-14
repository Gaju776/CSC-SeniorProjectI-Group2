# Secure communication across UAVs and ground stations

**Author:** Dorcas Bwenge Gaju
**Course:** CSC 59866 Senior Project I, Fall 2026
**Last updated:** December 14, 2026 (Assignment 6, final Semester I version)
**Status:** All twelve sections complete. Prototype v0.3 on branch `Gaju`; code commit `c2ed630`; CI [run #21](https://github.com/Gaju776/CSC-SeniorProjectI-Group2/actions/runs/49410845898) passed.

**Status labels used in this document.** **Proposed:** designed, not built. **Implemented:** built in the prototype. **Observed:** measured or seen in a test run, with a link to the evidence. **Blocked:** cannot be done yet because something it depends on is missing. **Deferred:** moved to Semester II on purpose.

## Progress note

**Assignment 6.** I fixed the most important problem from Assignment 5: a proxy whose counter file was missing used to start from zero, which let a replayed command through and reused counters. Now the counter file is created at enrollment and tied to its key, and a proxy refuses to start if the file is missing, damaged, or belongs to another key. The fix is to enroll a new key, which I also built (`enroll.py`, with re-key and revoke). The end-to-end path now runs three drones, and seven end-to-end tests pass (TS1 to TS4, TS6, TS7, and TS3 in both forms), plus 16 unit tests in CI. I also measured the radio for the first time: three drones on one emulated 57.6 kbit/s radio use 86.8% of it with protection, exactly what the earlier calculation predicted, so **Q2 is not met** when one drone is flown by hand. Under a heavier stress load, protection also added 65 ms at the 95th percentile, so **Q1 is not met** in that case. Both are the first problems for Semester II (Section 11.5). Still blocked: ArduPilot SITL and real GCS software.

**Assignment 5.** I built the first working path: a test GCS client, the GCS-side proxy, a link emulator, the drone-side proxy, and a mock autopilot over real network sockets. The normal and restart tests passed; the restart without the counter file failed, which led to this week's fix.

## Open question

What added delay is acceptable before an approach is too slow? Manual piloting probably needs a tighter limit than an autonomous mission. Q1 still uses a proposed 50 ms. This week's radio test showed that most of the added delay comes from waiting for a busy radio, not from encryption (Section 10.4), so the answer depends more on how full the link is than on the cipher. I still need a published basis for the limit.

## Contents

1. [Problem research and scope](#1-problem-research-and-scope)
2. [Requirements and system specification](#2-requirements-and-system-specification)
3. [Alternatives and selected solution](#3-alternatives-and-selected-solution)
4. [Architectural design](#4-architectural-design)
5. [Component design and interfaces](#5-component-design-and-interfaces)
6. [Data structure design](#6-data-structure-design)
7. [Algorithm design and execution](#7-algorithm-design-and-execution)
8. [Failures and security](#8-failures-and-security)
9. [Implementation and feasibility](#9-implementation-and-feasibility)
10. [Testing and verification](#10-testing-and-verification)
11. [Operation, maintenance, and future work](#11-operation-maintenance-and-future-work)
12. [Revision history and references](#12-revision-history-and-references)

---

## 1 Problem research and scope

### 1.1 Who has the problem

Teams that fly small unmanned aerial vehicles (UAVs, or drones) for search and rescue, inspection, mapping, agriculture, and delivery. More of these teams now fly several drones at once, sometimes from more than one ground control station (GCS). The drones may do different jobs at the same time. Some flights are autonomous, and others are flown by hand.

The people affected are the operators at the GCS, the organization that owns the drones and the mission data, and the people on the ground under the flight path. The systems involved are the flight controller on each drone and the GCS software.

| Stakeholder | What they need | What goes wrong today |
| --- | --- | --- |
| Operator running autonomous missions | Only their GCS can change the mission, and the telemetry on screen is real | Commands are accepted without any check unless signing is turned on |
| Operator piloting by hand | The same protection, plus a quick response between their input and the drone | Any delay added by security is felt directly in control |
| Organization or client | Routes, sites, and the operator's location stay private | Telemetry is sent as readable data that anyone in range can receive |
| People and property under the flight path | The drone is not taken over or made to behave unsafely | A forged or replayed command can stop a mission or change the drone's behavior |
| Autopilot and GCS developers | Protection that is easy to set up and light on the radio link | Key creation and delivery are left to each implementation |

### 1.2 Current workflow

1. Before the flight, the operator connects the GCS software to each drone over a telemetry radio, Wi-Fi, a cellular network, or a satellite link.
2. For an **autonomous** flight, the operator uploads a mission (a list of waypoints) and mostly watches telemetry. For a **manual** flight, the operator sends control inputs continuously, so delay matters more.
3. During the flight, the GCS sends commands such as take off, change the mission, or return home. Each drone keeps sending back telemetry: position, battery level, and mission status.
4. These messages use the MAVLink protocol, which the ArduPilot and PX4 autopilots use. *(Documented [1][3])*
5. If the team turned on MAVLink 2 message signing, both sides hold the same 32-byte secret key and each packet carries a 13-byte signature. If signing is off, which is the default in PX4, nothing is checked. *(Documented [2][3])*

![Diagram of the current workflow. An operator's ground control station on the left sends commands to three drones on the right over one shared link, and the drones send telemetry back. Below the link, a person within radio range can read the telemetry because it is not encrypted, and can replay or forge commands if signing is off. A note on the left says MAVLink has no encryption and signing is optional. A note on the right states the Semester I contribution: compare existing protection options on this same link.](assets/uav-gcs-workflow.png)

*Figure 1. Current workflow for a team flying three drones from one ground station, showing where an outsider can interfere. Sketch by the author; editable source in [assets/uav-gcs-workflow.svg](assets/uav-gcs-workflow.svg).*

### 1.3 The difficulty

- **No encryption.** MAVLink sends every message as readable data. Anyone within radio range, or anyone on the network path for cellular and satellite links, can read positions, missions, and battery levels. *(Documented [2])*
- **Signing is optional and limited.** Signing proves who sent a message but does not hide it. It is off by default in PX4, and the specification leaves key creation and delivery to each implementation. *(Documented [2][3])*
- **Protection has a cost.** Signing adds 13 bytes to every packet, and encryption adds more. How much this matters depends on packet size and available bandwidth. On a slow radio shared by several drones, this overhead, the processing it needs, and the work of managing keys may explain why protection is often left off. *(13 bytes: Documented [2]. Reasons: Assumed, A1)*
- **No built-in key lifecycle.** Signing does not handle key rotation, revocation, or recovery by itself. In PX4 the key is stored on the drone's SD card, and changing it needs a message signed with the current key. *(Documented [2])*
- **The replay protection has been attacked.** Signing relies on timestamps, and researchers broke this protection by manipulating GPS time without knowing the key. *(Documented [4])*
- **Several drones make keys harder.** If all drones share one key, losing one drone exposes the others. *(Assumed, A3)*

### 1.4 Concrete scenario

*Illustrative scenario. The team is invented; the weaknesses it shows are documented in the sources.*

A volunteer search-and-rescue team flies three drones over a forest to find a missing hiker. Drones 1 and 2 fly autonomous search patterns. The operator flies Drone 3 by hand to look closely under the trees. All three are controlled from one laptop GCS at the trailhead over one telemetry radio.

- **With signing off (the PX4 default).** Someone parked nearby with an inexpensive radio receiver can see each drone's live position and the search pattern. They can also record a "return to launch" command and send it again later, pulling a drone off the search. Research has shown that attacks of this kind can stop a drone's ongoing mission [1].
- **With signing on and one shared key.** The replayed command is now rejected. But Drone 2 crashes in the forest and someone recovers it. PX4 stores the signing key on the drone's SD card [2], and the same key works for Drones 1 and 3.
- **With full encryption.** Outsiders can no longer read telemetry. But every packet is larger, and three drones share one slow radio. If the link fills up, Drone 3's manual control starts to lag, which is risky close to trees.
- **What the team needs.** Protection that hides and checks every message, keeps working when a drone is lost, and still leaves enough bandwidth and speed for manual control.

### 1.5 Evidence and assumptions

| # | Statement | Label | Source |
| --- | --- | --- | --- |
| E1 | MAVLink is widely used for GCS-based drone control, and its weaknesses can be used to disable a drone's ongoing mission. | Documented | [1] |
| E2 | MAVLink 2 signing gives authentication and integrity only. Messages stay readable, and signing is off by default in PX4. | Documented | [2] |
| E3 | Signing adds a 13-byte signature to every MAVLink 2 packet. | Documented | [2] |
| E4 | PX4 stores the signing key on the drone's SD card. Changing or disabling the key needs a message signed with the current key. | Documented | [2] |
| E5 | Key generation is left to each implementation. The specification recommends that the GCS share the key over a secure link. | Documented | [3] |
| E6 | Researchers attacked MAVLink 2 signing by manipulating GPS-based timestamps, without knowing the key. | Documented | [4] |
| E7 | Researchers added encryption to MAVLink in a modified version of ArduPilot. Of four ciphers tested, ChaCha20 used the least processing power and memory. | Documented | [5] |
| E8 | DTLS 1.3 is a standard secure channel for datagram traffic; its replay detection is optional. | Documented | [6] |
| E9 | The US Defense Innovation Unit funded cybersecurity improvements to the open-source PX4 autopilot. | Reported | [8] |
| A1 | Operators leave signing and encryption off because of bandwidth overhead, processing cost, and the work of managing keys. | Assumed | To test |
| A2 | With several drones on one radio, the extra bytes from protection matter more than the processing cost on each drone. | Assumed | To test |
| A3 | There is no widely adopted method for managing a separate key for each drone in a MAVLink fleet. | Assumed | Not found so far |
| A4 | Manual piloting is more sensitive to added delay than autonomous missions. | Assumed | To test |

### 1.6 Scope

**Problem statement.** For drone teams that control one or more drones from a ground station, readable and easily forged MAVLink messages let an outsider track missions or interfere with a flight. My project will investigate how to protect commands and telemetry between one GCS and its drones so that messages cannot be read, altered, faked, or replayed, while keeping the added delay and bandwidth small enough for manual piloting.

**Six-week contribution.** One protected command path, from one GCS to simulated drones:

- **Operation:** the GCS sends a protected command to an enrolled drone, the drone acts on it, and the drone's protected telemetry reaches the GCS.
- **Normal case:** a valid command is accepted and acknowledged.
- **Adverse case:** a captured command is replayed later and is rejected without changing the drone's behavior.
- **Inputs:** one GCS, one to three simulated drones, test keys only, and a simulated link with added delay, loss, and a bandwidth limit.
- **Measurement:** added delay and added bytes per message, compared with the unprotected baseline.

**Semester II goal.** A complete protection layer for one or more drones and ground stations that adds key changes during a mission, cutting off a lost or captured drone without grounding the others, recovery after a dropped link or reboot, and tests with 5 and 10 simulated drones. Handing a drone from one GCS to another is a stretch goal.

**Out of scope.**

- Real flights and real drone hardware; all testing is in simulation.
- Designing a new encryption or key-exchange algorithm.
- Changing keys during a flight, over the air, and handing a drone from one GCS to another (deferred to Semester II). Enrolling, re-keying, and revoking on the ground were added this semester (Section 6).
- Video streams and other payload data; only command and telemetry messages are covered.
- Defending against radio jamming, or GPS spoofing of the drone's navigation.
- Securing the GCS computer itself, such as malware or operator accounts.
- Large swarms and drone-to-drone mesh networks.
- Military systems and export-controlled technology.
- Aviation certification and regulation.

---

## 2 Requirements and system specification

The requirements below describe what the protected link must do, not how it does it. The mechanism is chosen in Section 3. IDs stay fixed so later sections and tests can refer to them. **F** marks a functional requirement, **C** a correctness rule that must never be broken, and **Q** a quality target. The checks were written before any test ran; the result of each one is in Section 10.3.

### 2.1 Functional requirements

| ID | Required behavior | How to check it (acceptance check) |
| --- | --- | --- |
| F1 | Before flight, a drone can be **enrolled** with the GCS so that the two can exchange protected messages. | Enroll one test drone, then send one command and confirm it is accepted. |
| F2 | The GCS can send a **command** (for example "return to launch") to an enrolled drone, and the drone acts on it and sends back an acknowledgment. | Send the command; confirm the simulated drone changes mode and the GCS receives the acknowledgment. |
| F3 | An enrolled drone's **telemetry** (position, battery, mode) reaches the GCS with the same values the drone sent. | Compare the values logged on the drone with the values shown at the GCS for 100 messages. |
| F4 | The GCS can work with **up to three drones at once**, and each drone accepts only messages meant for it. | Run three drones; send a command addressed to Drone 2 and confirm only Drone 2 acts. |
| F5 | Every **rejected** message is logged with the time, the drone, and the reason (altered, unknown sender, or replayed). | Trigger each rejection type once and inspect the log. |

### 2.2 Correctness rules

These must hold in every run, not just most runs. A system could satisfy them by rejecting everything, which is why F2 and F3 require that valid messages still get through.

| ID | Rule that must never be broken | How to check it |
| --- | --- | --- |
| C1 | A drone **never acts on an altered message** or on a message from a device that was not enrolled. | Change bytes in a captured command and resend it; send a command from an unenrolled test device. Both must be rejected, and the drone's mode must not change. |
| C2 | A drone **never acts on the same command twice.** A recorded valid command sent again later is rejected. | Capture a valid command, resend it 30 seconds later, and confirm it is rejected and logged. Repeat after restarting the GCS software. |
| C3 | **No command or telemetry content can be read** by someone who captures the traffic without the key. | Capture all traffic on the simulated link and try to decode it with a standard MAVLink decoder; no field values may be recovered. |

### 2.3 Quality targets (proposed)

Both targets are still **proposed** values: I kept them unchanged so the measurements could be judged against the targets I set in advance. Both were measured this week, and neither is met in the hardest case.

| ID | Measure | Proposed target | Conditions |
| --- | --- | --- | --- |
| Q1 | Delay added by protection to a command, from the GCS sending it to the drone accepting it | At least 95 of 100 commands arrive no more than **50 ms** later than the same commands without protection | Three simulated drones on the simulated radio link described in A6; commands that time out count as misses |
| Q2 | Share of link capacity used by three drones' telemetry and commands | Stays **below 80%** of the link's capacity | Same link and message rates as the unprotected baseline |

**Why these values.** The 50 ms value is a starting point chosen to stay well below the reaction time of a human pilot; it is not based on a measurement yet (see the open question). The 80% limit leaves room for bursts and retransmissions on a shared radio.

**Observed (Section 10.4, TS5).** Q2: three drones, one flown by hand, on one emulated 57.6 kbit/s radio used **86.8%** of the link with protection, against 54.9% without: **not met**. This matches the earlier calculation exactly. Q1: with no radio limit, protection added about 0.1 ms. On the emulated radio, under a stress load with a command every 0.25 s and 10% loss, it added **65 ms at the 95th percentile: not met**, because frames wait for a link that is more than 90% busy. Both are still measured on one computer with stand-in software, not on a real radio.

### 2.4 Example inputs and outputs

**Ordinary case (F2).** The operator tells Drone 1 to return home during a search.

```text
Input   GCS -> Drone 1   command: RETURN_TO_LAUNCH   (protected, message #1042)
Output  Drone 1          switches to return-to-launch mode
        Drone 1 -> GCS   acknowledgment: ACCEPTED    (protected)
        Observer         sees only unreadable bytes on the link
```

**Unsuccessful case (C2).** An outsider recorded message #1042 and sends the same bytes again 30 seconds later, after the operator has sent Drone 1 back to its search.

```text
Input   Outsider -> Drone 1   exact copy of message #1042
Output  Drone 1               rejects it and keeps searching
        Drone 1 log           "14:02:31 rejected: replayed message"
        GCS                   no change; operator sees a warning count go up
```

### 2.5 Assumptions

| ID | Assumption | How I will check it |
| --- | --- | --- |
| A5 | The GCS computer and the drone's software are not themselves compromised; the attacker only has access to the link. | Stated as a boundary; revisited in Section 8. |
| A6 | A simulated link with added delay, loss, and a bandwidth limit similar to a telemetry radio (about 57,600 bits per second) is close enough to show relative costs between approaches. | Compare against published telemetry-radio settings before measuring. |
| A7 | Keys can be installed safely while the drone is on the ground, over a cable or in person, before flight. | Stated as a boundary; secure enrollment over the air is not attempted. |
| A8 | The simulated drones send telemetry at rates similar to a real autopilot's default settings. | Check the simulator's default message rates against autopilot documentation. |

### 2.6 Constraints

- Everything must run on a student laptop, in simulation, with free and open-source software.
- Only existing, standardized encryption algorithms may be used ([7] and [6] list candidates).
- The GCS software and autopilot must still receive normal MAVLink messages after protection is removed, so existing tools keep working.
- The six-week work is limited to one GCS and one to three drones.

---

## 3 Alternatives and selected solution

### 3.1 Approaches compared

| Approach | What it is |
| --- | --- |
| **A. No protection (baseline)** | Plain MAVLink, as most drones run today. Every other approach is measured against it. |
| **B. MAVLink 2 signing** | Built into ArduPilot and PX4. Adds a 13-byte signature and timestamp to each packet using one shared 32-byte key [2][3]. |
| **C. Per-message authenticated encryption** | Each MAVLink message is encrypted and given a check value before it is sent, similar to the MAVSec research prototype [5]. Candidate algorithms: Ascon-AEAD128 [7], ChaCha20-Poly1305 [9], AES-GCM. |
| **D. Secure tunnel (DTLS 1.3)** | The whole MAVLink stream is carried inside a standard secure channel that first runs a handshake to set up keys [6]. |

### 3.2 Comparison against the same requirements

Each entry says where it comes from: **(doc)** a source states it, **(judg.)** my judgment from reading, **(exp.)** measured in the feasibility experiment in Section 9, with the test ID. D was compared on paper only.

| Requirement | A. No protection | B. Signing | C. Per-message encryption | D. DTLS 1.3 tunnel |
| --- | --- | --- | --- | --- |
| F1 Enroll a drone | Nothing to enroll | Key loaded by hand; delivery left open (doc [3]) | One key per drone, installed on the ground (A7); enrollment step still to design | Handshake with pre-shared keys or certificates (doc [6]) |
| F2, F3 Commands and telemetry get through | Yes (exp. T1) | Yes (exp. T1) | Yes (exp. T1) | Yes on IP links (doc [6]) |
| F4 Each drone accepts only its own messages | No (exp. T6) | No with one shared fleet key (exp. T6) | Yes, separate key per drone (exp. T6) | Yes, one session per drone (judg.) |
| C1 Reject altered or unknown-sender messages | No (exp. T2, T3) | Yes (exp. T2, T3) | Yes (exp. T2, T3) | Yes (doc [6]) |
| C2 Reject replayed commands | No (exp. T4) | Yes (exp. T4), but rejected 47 of 1,000 valid late messages (exp. T8); timestamps attacked through GPS time (doc [4]) | Yes with a 64-message window and saved counters (exp. T4, T8, T9) | Optional feature that must be turned on (doc [6]) |
| C3 Content unreadable | No (exp. T5) | No, latitude readable (exp. T5) | Yes (exp. T5) | Yes (doc [6]) |
| Q1 Time on the link for one command at 57.6 kbit/s | 7.8 ms (exp.) | 10.1 ms (exp.) | 11.3 ms, 3.5 ms more than A (exp.) | Not measured; handshake plus per-record cost |
| Q2 Bytes added per message | 12 (exp.) | 25 (exp.) | 32 (exp.) | Not measured; record header and tag on top of the MAVLink frame (doc [6]) |
| Works over a serial telemetry radio | Yes | Yes | Yes | Designed for datagram networks such as IP (doc [6]; judg.) |

### 3.3 Selected solution

I selected **approach C: per-message authenticated encryption, with a separate key for each drone, a 4-byte message counter checked against a 64-message replay window, and counters saved across restarts.** ChaCha20-Poly1305 is the provisional cipher.

**Why.** C is the only approach that met every correctness rule in the experiment (C1, C2, C3) and the per-drone requirement F4. B blocks forgeries but leaves positions readable (C3 fails) and, as usually deployed, uses one key for the whole fleet (F4 fails). D could meet the security rules, but it needs an IP link and a handshake that must restart after a dropped connection, which does not fit a serial telemetry radio and would take most of the six weeks to set up. A stays as the baseline for every measurement.

**What it costs.** C adds 32 bytes per message, compared with 12 for A and 25 for B. That is about 3.5 ms more link time per command. On one shared 57.6 kbit/s channel, three drones with one flown by hand use 86.8% of the link, which was first calculated (Section 9.3) and then observed on the emulated radio (Section 10.4). On a link that full, frames also wait longer, so Q1 is affected too. This is the main risk I carry into Semester II.

### 3.4 Decision record 1: protection approach

| | |
| --- | --- |
| **Context** | The project must make commands and telemetry unreadable, unforgeable, and not replayable (C1 to C3) on a slow serial radio, for one to three drones, within six weeks. |
| **Options** | A. No protection. B. MAVLink 2 signing. C. Per-message authenticated encryption. D. DTLS 1.3 tunnel. |
| **Choice** | C, with a separate key per drone, a 64-message replay window, saved counters, and ChaCha20-Poly1305 as the provisional cipher. |
| **Reasons** | Only C passed tests T1 to T9 in the experiment. It works over a serial link without a handshake. ChaCha20 was the most efficient cipher on autopilot hardware in MAVSec [5]. |
| **Consequences** | +32 bytes per message, which puts Q2 at risk on a shared channel. I must design key enrollment and counter saving myself, because no standard covers them for MAVLink. The message format is my own, so it needs careful review. |
| **Reconsider if** | The target drones use IP links and DTLS overhead is measured as acceptable; the 32 bytes make Q2 impossible even with lower telemetry rates; or ChaCha20 is too slow on a flight controller, in which case Ascon-AEAD128 [7] or AES-GCM is compared. |

### 3.5 Decision record 2: where the protection runs

| | |
| --- | --- |
| **Context** | The protection has to sit somewhere between the GCS software and the autopilot. Constraint 2.6 requires that existing GCS software and autopilots keep receiving normal MAVLink. |
| **Options** | (a) Change the autopilot firmware, as MAVSec did [5]. (b) Change the GCS software. (c) Run a separate proxy at each end of the link: one on the operator laptop, one on each drone. |
| **Choice** | (c) A proxy at each end. Plain MAVLink stays inside each machine; only protected frames cross the link (Figures 2 and 3). |
| **Reasons** | It works with unmodified ArduPilot or PX4 and unmodified GCS software. It is small enough to build and test in six weeks. The same proxy code serves both ends. |
| **Consequences** | One extra hop at each end, which adds delay I still need to measure. On a real drone it needs a small companion computer between the radio and the flight controller. Plain MAVLink still flows between the proxy and the autopilot inside the drone, which is acceptable under assumption A5. |
| **Reconsider if** | The target drones have no companion computer; the proxy hop pushes command delay past Q1; or an autopilot adds built-in encryption that meets C1 to C3. |

### 3.6 Sources behind the comparison

- **MAVLink signing guide [3] and PX4 signing guide [2]** support every entry for approach B: what signing protects, the 13-byte size, the shared key, and that key delivery is left open.
- **Colton et al. [4]** supports the weakness of B on replay protection (C2).
- **MAVSec, Allouch et al. [5]** supports approach C and decision 2(a): encryption can run on autopilot software, and ChaCha20 was the most efficient cipher there.
- **RFC 9147 [6]** supports approach D: its handshake, protection, optional replay detection, and design for datagram networks.
- **NIST SP 800-232 [7]** supports Ascon as the alternative cipher for C.
- **RFC 8439 [9]** supports the rule that a ChaCha20-Poly1305 nonce must never repeat under the same key, which is why counters must be saved.
- **My experiment (Section 9)** supports every entry marked (exp.).

---

## 4 Architectural design

### 4.1 Context view

![Context view. The operator uses unchanged GCS software, which sends plain MAVLink to a GCS-side proxy on the same machine. The GCS-side proxy and a drone-side proxy form the secure link layer built in this project, connected by a protected, simulated radio link. The drone-side proxy passes plain MAVLink to an unchanged autopilot running in a simulator, for one to three drones. Keys are enrolled into both proxies on the ground before flight. An outsider in radio range can listen to, alter, replay, or forge messages on the link.](assets/context-view.png)

*Figure 2. Context view: what the secure link layer connects to. Editable source: [assets/context-view.svg](assets/context-view.svg).*

The operator keeps using normal GCS software, and the autopilot is unchanged. The project adds a secure link layer between them. Keys are installed in both proxies on the ground before flight (assumption A7). The outsider can reach only the radio link; the GCS computer and the drone's own software are assumed to be safe (assumption A5).

### 4.2 Architecture view

![Architecture view. On the operator laptop, GCS software talks plain MAVLink over local UDP to the GCS-side proxy, which contains a protector, a checker, a replay guard, and a router that picks each drone's key. It saves a key table, a counter file, and an event log. Protected frames pass through a link emulator that simulates a 57.6 kbit/s radio with delay, 10 percent loss, and late packets. An attack test harness taps the emulator. On each of one to three simulated drones, a drone-side proxy with a checker, replay guard, and protector talks plain MAVLink over local UDP to an unchanged autopilot simulator, and saves its own key, counter file, and event log.](assets/architecture-view.png)

*Figure 3. Architecture view: running parts, where they run, how they communicate, and what they save. Editable source: [assets/architecture-view.svg](assets/architecture-view.svg).*

| Part | Responsibility | Runs on | Talks to | Saved state | Build, reuse, or simulate |
| --- | --- | --- | --- | --- | --- |
| GCS software | Operator sends commands and sees telemetry | Operator laptop | GCS-side proxy (plain MAVLink, local UDP) | Its own settings only | Reuse, unchanged |
| GCS-side proxy | Protects commands to each drone; checks and decrypts telemetry; logs rejections | Operator laptop | GCS software; link emulator (protected frames) | Key table, counter file, event log | Build |
| Link emulator | Stands in for the radio: bandwidth limit, delay, loss, late packets, one shared channel | Operator laptop | Both proxies (protected frames over UDP) | None | Build (simulates the radio) |
| Attack test harness | Captures, alters, replays, and forges frames for tests T2 to T9 | Operator laptop | Link emulator | Captured frames for the test run | Build (test only) |
| Drone-side proxy | Checks and decrypts commands; drops bad ones; protects telemetry; logs rejections | Each drone (a companion computer on a real drone) | Link emulator; autopilot (plain MAVLink, local UDP) | This drone's key, counter file, event log | Build |
| Autopilot | Flies the drone and acts on commands | Each drone | Drone-side proxy | Its own parameters | Reuse, run in a simulator (for example ArduPilot SITL [11]) |

### 4.3 Communication

- **Inside one machine:** plain MAVLink over local UDP, between the GCS software and the GCS-side proxy, and between the drone-side proxy and the autopilot. It never leaves the machine.
- **Across the link:** only protected frames. In the simulator, UDP stands in for the serial radio, and the link emulator applies the radio's limits.
- **Protected frame layout:** the 10-byte MAVLink header (readable for routing, but covered by the authentication check), a 4-byte counter, the encrypted payload, a 16-byte authentication tag, and a 2-byte CRC. That is 32 bytes more than the payload, compared with 12 for plain MAVLink.

### 4.4 What I build, reuse, or simulate

- **Build:** both proxies (shared code), the link emulator, the attack test harness, and the key and counter files.
- **Reuse:** GCS software, the autopilot, and the `cryptography` library for ChaCha20-Poly1305 and AES-GCM.
- **Simulate:** the drones (autopilot simulator), the radio (link emulator), and the attacker (test harness).

### 4.5 What was built

Status at prototype v0.3 (commit `c2ed630`).

| Part in Figure 3 | Status | Code |
| --- | --- | --- |
| GCS-side and drone-side proxies | **Implemented** over UDP on one computer; startup checks refuse a missing, damaged, or mismatched counter file | [udp_path.py](prototype/uavsec/udp_path.py), [secure_link.py](prototype/uavsec/secure_link.py) |
| Link emulator and attack harness | **Implemented**: one channel per drone, a shared 57.6 kbit/s limit, loss, delay; records, holds, and injects frames | `LinkEmulator` in udp_path.py |
| Saved state | **Implemented**: `keys.json`, `counters.json` (tied to its key), and `events.log` per proxy | secure_link.py |
| Enrollment, re-key, revoke (R1) | **Implemented** on the ground only | [enrollment.py](prototype/uavsec/enrollment.py), [enroll.py](prototype/enroll.py) |
| Three drones | **Implemented** in the end-to-end tests (TS3, TS5, TS6) | run_end_to_end.py |
| GCS software | **Simulated** by a test client that sends commands and manual control and collects telemetry. Real GCS software is **blocked** until the autopilot simulator runs | `TestGCS` |
| Autopilot | **Simulated** by a mock that acts on COMMAND_LONG, answers COMMAND_ACK, and streams telemetry. ArduPilot SITL is **blocked**: not yet installed and tested on my laptop | `MockAutopilot` |
| Key changes during flight, GCS handover | **Deferred** to Semester II (Section 11.4) | |

---

## 5 Component design and interfaces

### 5.1 Component responsibilities

Both proxies are built from the same components.

| Component | Responsibility | State it reads or changes |
| --- | --- | --- |
| Frame reader | Reads plain MAVLink from the local side, or protected frames from the link, and finds frame boundaries | None |
| Router | Picks the key and counter record for the drone a frame is addressed to or comes from | Reads the key table |
| Protector | Adds the next counter, encrypts the payload, and adds the authentication tag | Increases and saves the sent counter |
| Replay guard | Rejects a counter that is too old or already seen; accepts late packets inside a 64-message window | Reads, then updates, the received counter and window |
| Checker | Checks the tag and decrypts the payload; rejects anything that fails | None directly; tells the replay guard to record a counter only after a frame passes |
| Forwarder | Sends accepted plain MAVLink to the local side, or protected frames to the link | None |
| Event log | Records every rejected frame with time, drone, and reason (F5) | Appends to the log file |
| Key and counter store | Loads keys at startup; refuses to start if the counter file is missing, damaged, or belongs to another key; saves counters so they survive a restart | Key table file, counter file |
| Enrollment tool | On the ground: creates a drone's key on both sides with a fresh counter entry; re-keys or revokes a drone | Writes the key table and counter file |

### 5.2 Interface contract: deliver a protected command (OP-1)

**Linked requirements:** F2 (a command reaches the drone and is acknowledged), C1 (altered or unknown-sender frames rejected), C2 (replays rejected), C3 (content unreadable), and F5 (rejections logged). Telemetry from the drone uses the same two calls in the opposite direction.

**Calls.**

```text
GCS-side proxy:    protect(drone_id, mavlink_frame)  -> protected_frame | error
Drone-side proxy:  accept(protected_frame)           -> (ACCEPTED, mavlink_frame) | (REJECTED, reason)
```

| | `protect` (GCS side) | `accept` (drone side) |
| --- | --- | --- |
| **Input** | Drone ID (MAVLink system ID, 1 to 3) and one plain MAVLink 2 frame from the GCS software | One protected frame from the link |
| **Preconditions** | The drone is enrolled (its key is in the key table); the counter file is loaded | This drone's key and counter file are loaded |
| **Output** | Protected frame: header, counter, encrypted payload, tag, CRC (payload + 32 bytes) | On success, the original plain MAVLink frame, forwarded to the autopilot |
| **State changes** | `next_counter` for that drone increases by 1. When it passes `reserved_until`, a new block of 256 is reserved and saved before the frame is sent (Section 6.2) | Only if the frame passes every check: `highest` and `window` are updated, and `restart_floor` is saved when `highest` enters a new block. A rejected frame changes nothing. |
| **Errors** | `UNKNOWN_DRONE`: no key for that ID. `REVOKED`: that drone's key was revoked. `STORAGE_FAILED`: a new counter block could not be saved. In each case nothing is sent and the error is logged | `MALFORMED`: not a valid frame. `NOT_PROTECTED`: plain MAVLink arrived on the link. `REVOKED`: the sender's key was revoked. `UNKNOWN_SENDER`: no key for that system ID. `REPLAYED`: counter too old or already seen. `AUTH_FAILED`: tag check failed (altered frame or wrong key). `STORAGE_FAILED`: the new restart floor could not be saved. Each is logged and nothing is forwarded. |
| **At startup** | `STARTUP_REFUSED`: `COUNTER_FILE_MISSING`, `COUNTER_FILE_DAMAGED`, or `COUNTER_FILE_WRONG_KEY`. The proxy does not start, so it can neither send nor accept anything. | Same |

**Successful example (F2).**

```text
GCS software -> GCS proxy   COMMAND_LONG RETURN_TO_LAUNCH, target drone 1   (45 bytes, plain)
GCS proxy                   drone 1 next_counter 1042; reserved_until 1280, so no save needed
GCS proxy -> link           header | counter 1042 | encrypted payload | tag | CRC   (65 bytes)
Drone 1 proxy               counter 1042 is new; tag valid; decrypts
Drone 1 proxy -> autopilot  original 45-byte COMMAND_LONG; drone switches to return-to-launch
                            highest 1041 -> 1042; restart_floor 1280 already saved
```

**Unsuccessful example: replay (C2).**

```text
Attacker -> link            exact copy of the 65-byte frame with counter 1042, sent 30 s later
Drone 1 proxy               counter 1042 already seen -> REJECTED, REPLAYED
Event log                   "14:02:31 drone 1 rejected: REPLAYED (counter 1042)"
Autopilot                   receives nothing; state unchanged
```

**Unsuccessful example: altered frame (C1).**

```text
Attacker -> link            the same frame with one bit changed in the encrypted payload
Drone 1 proxy               tag check fails -> REJECTED, AUTH_FAILED; counter not recorded
```

**Details resolved this week.**

- **Counter saving:** counters are reserved and saved in blocks of 256 (Section 6.2), so a restart never reuses or re-accepts a counter.
- **After a restart:** the restarted proxy sends a protected `RESYNC` message with its saved floor, so the other side skips ahead instead of having its messages rejected (Section 7.4).
- **Key file and enrollment:** the key record format is R1 in Section 6.1; enrollment writes it on the ground before flight.
- **Many rejections in a row:** the proxy keeps rejecting and logging; flight safety is left to the autopilot's own link-loss failsafe (Section 8.1).

**Implemented:** `protect` and `accept` in [secure_link.py](prototype/uavsec/secure_link.py) follow this contract, including every error name. The Assignment 5 difference is fixed: a failed counter-file write now gives `STORAGE_FAILED` and nothing is sent (observed in TS7).

**Still open:** the most messages per second one proxy can handle. The radio test carried about 90 messages per second without trouble, but the limit was not searched for.

---

## 6 Data structure design

### 6.1 Records

Each proxy keeps a small amount of data. The GCS-side proxy keeps one key record, one send record, and one receive record for each drone. Each drone-side proxy keeps the same three records for the GCS.

**R1. Key record** (one per enrolled drone at the GCS; one for the GCS on each drone)

| Field | Type | Sample value | Notes |
| --- | --- | --- | --- |
| `peer_sysid` | integer, 1 to 255 | `1` | MAVLink system ID of the other side |
| `key` | 32 random bytes, stored as hex | `9f3c…a1` (64 hex characters) | Generated once at enrollment |
| `cipher` | text | `"chacha20poly1305"` | Provisional choice (Section 3.4) |
| `enrolled_on` | date | `2026-11-28` | Set during enrollment (F1) |
| `status` | text | `"active"` | `"revoked"` after revocation; the key itself is then erased (implemented) |

**R2. Send record** (one per peer, for messages this proxy sends)

| Field | Type | Sample value | Notes |
| --- | --- | --- | --- |
| `peer_sysid` | integer | `1` | Links to R1 |
| `next_counter` | unsigned 32-bit | `1042` | In memory only; the counter for the next frame |
| `reserved_until` | unsigned 32-bit | `1280` | Saved to disk; counters up to this value may be used |

**R3. Receive record** (one per peer, for messages this proxy receives)

| Field | Type | Sample value | Notes |
| --- | --- | --- | --- |
| `peer_sysid` | integer | `255` (the GCS) | Links to R1 |
| `highest` | unsigned 32-bit | `1042` | In memory; highest counter accepted so far |
| `window` | 64-bit bitmap | `0b…1011` | In memory; which of the last 64 counters were already accepted |
| `restart_floor` | unsigned 32-bit | `1280` | Saved to disk; after a restart, any counter at or below it is rejected |

**R4. Protected frame** (only on the link, never saved)

| Part | Size | Sample value | Notes |
| --- | --- | --- | --- |
| MAVLink header | 10 bytes | `FD 21 02 00 …` | Readable; covered by the tag. Flag `0x02` marks a protected frame |
| Counter | 4 bytes | `1042` | Readable; used for the replay check |
| Encrypted payload | same as the plain payload | 33 bytes for COMMAND_LONG | |
| Authentication tag | 16 bytes | | Fails if any byte of header or payload changes |
| CRC | 2 bytes | | MAVLink's normal error check |

The 12-byte nonce is not sent. Both sides rebuild it from the sender's system ID, component ID, and the counter.

**R6. Key fingerprint** (one per peer, stored in `counters.json` next to its counters)

| Field | Type | Sample value | Notes |
| --- | --- | --- | --- |
| `key_id` | 16 hex characters | `"3f9a0c1d2e4b5a69"` | First 64 bits of the SHA-256 of the key. Shows which key the saved counters belong to, without storing the key |

**R5. Event log entry** (appended for every rejected frame, F5)

| Field | Type | Sample value |
| --- | --- | --- |
| `time` | timestamp | `2026-11-28 14:02:31` |
| `peer_sysid` | integer | `1` |
| `counter` | unsigned 32-bit | `1042` |
| `reason` | text | `"REPLAYED"` |

### 6.2 Relationships, ownership, and persistence

- At the GCS, each R1 key record has exactly one R2 and one R3 record for the same drone. A drone has exactly one of each, for the GCS.
- Each proxy **owns** its own records. Nothing is shared between machines except the key, which is copied once during enrollment.

| Record | Saved? | Where | When it is written |
| --- | --- | --- | --- |
| R1 Key | Yes | `keys.json`, readable only by the operator account (file mode 600) | At enrollment, re-key, or revocation |
| R6 Key fingerprint | Yes | `counters.json` | At enrollment and re-key, together with counters reset to 0 |
| R2 `reserved_until` | Yes | `counters.json` | Before the first counter of a new block is used |
| R3 `restart_floor` | Yes | `counters.json` | When `highest` moves into a new block |
| R2 `next_counter`, R3 `highest` and `window` | No | Memory | Every frame |
| R5 Event log | Yes | `events.log`, append only | Every rejection |

**Counter blocks.** Counters are reserved in blocks of 256 (block size `B = 256`), so the counter file is written once every 256 messages instead of every message. Every write goes to a temporary file that is flushed to disk and then renamed over the old file, so a crash leaves either the old or the new value, never a half-written one.

**Implemented:** R1 to R6 work as described, with `B = 256` and atomic writes. Examples from the last run: [keys.json](prototype/evidence/state/ts6/gcs/keys.json) (keys removed from the evidence, drone 3 revoked) and [counters.json](prototype/evidence/state/ts3_saved/drone1/counters.json).

**Why counters may restart at 0 after a re-key.** A nonce must never repeat *under the same key* [9]. A new key starts a new sequence, and frames made with the old key fail the tag check, so old frames cannot be replayed (observed in TS3).

### 6.3 Rules

| ID | Rule | How it is kept |
| --- | --- | --- |
| D1 | Each `peer_sysid` appears once in the key table | Enrollment refuses an ID that already exists |
| D2 | Each drone has its own random key | Generated with the operating system's secure random source at enrollment |
| D3 | A counter is **never reused** with the same key, even after a restart (needed for ChaCha20-Poly1305 security [9]) | `next_counter` never passes `reserved_until`; after a restart, sending starts at `reserved_until + 1` |
| D4 | A counter is **accepted at most once** per sender (protects C2) | The window marks each accepted counter; after a restart, nothing at or below `restart_floor` is accepted |
| D5 | `restart_floor` is always at least as high as any counter ever accepted | It is set to the end of the block that `highest` is in, and saved before `highest` passes it |
| D6 | A proxy **never starts from unknown counters** | `counters.json` is created only by enrollment and carries the key's fingerprint (R6); if it is missing, unreadable, or for another key, startup is refused (`STARTUP_REFUSED`) |

---

## 7 Algorithm design and execution

### 7.1 Pseudocode

```text
constant B = 256            # counters per reserved block
constant W = 64             # replay window size

# ---------- enrollment (on the ground, before flight) ----------
enroll(drone, replace = false):
    if drone already active and not replace:  refuse         # rule D1
    key = 32 secure random bytes                              # rule D2
    on both sides: keys.json[peer] = key, status active
                   counters.json[peer] = (key_id(key), reserved_until 0, restart_floor 0)

revoke(drone):  keys.json[drone].status = revoked; erase the key

# ---------- startup (both proxies) ----------
on_start():
    keys  = load("keys.json")                      # active keys; revoked IDs kept as a list
    saved = load("counters.json")
    if saved is missing:                           refuse_start("COUNTER_FILE_MISSING")   # rule D6
    if saved is unreadable:                        refuse_start("COUNTER_FILE_DAMAGED")
    for each peer in keys:
        if saved.key_id[peer] != key_id(keys[peer]): refuse_start("COUNTER_FILE_WRONG_KEY")
    for each peer in keys:
        send[peer].next_counter   = saved.reserved_until[peer] + 1
        send[peer].reserved_until = saved.reserved_until[peer]
        recv[peer].highest        = saved.restart_floor[peer]
        recv[peer].window         = all bits set     # treat everything up to the floor as seen
        recv[peer].restart_floor  = saved.restart_floor[peer]
    for each peer:
        send_protected(peer, RESYNC(floor = recv[peer].restart_floor))

# ---------- sending side ----------
protect(peer, plain_frame):
    if peer is revoked:             log(peer, "REVOKED");        return error
    if peer not in keys:            log(peer, "UNKNOWN_DRONE");  return error
    s = send[peer]
    c = s.next_counter
    if c > s.reserved_until:
        new_limit = s.reserved_until + B
        if not save_atomically(counters, peer, reserved_until = new_limit):
            log(peer, "STORAGE_FAILED");  return error     # never send with an unsaved counter
        s.reserved_until = new_limit
    s.next_counter = c + 1
    header = plain_frame.header with flag PROTECTED, length = payload length
    nonce  = sysid || compid || six zero bytes || c
    sealed = AEAD_encrypt(keys[peer], nonce, plain_frame.payload, associated_data = header)
    return header || c || sealed || crc(header || c || sealed)

# ---------- receiving side ----------
accept(frame):
    if not valid_mavlink_v2(frame):          return reject("MALFORMED")
    if not frame.header.flag PROTECTED:      return reject("NOT_PROTECTED")
    peer = frame.header.sysid;  c = frame.counter
    if peer is revoked:                      return reject("REVOKED")
    if peer not in keys:                     return reject("UNKNOWN_SENDER")
    lock(recv[peer]):                        # check and record happen together
        r = recv[peer]
        if not replay_ok(r, c):              return reject("REPLAYED")
        plain = AEAD_decrypt(keys[peer], nonce(peer, c), frame.sealed, frame.header)
        if plain is FAILED:                  return reject("AUTH_FAILED")   # state unchanged
        if block_end(c) > r.restart_floor:
            if not save_atomically(counters, peer, restart_floor = block_end(c)):
                return reject("STORAGE_FAILED")
            r.restart_floor = block_end(c)
        record(r, c)                         # update highest and window
    if plain is RESYNC(floor):               send[peer].next_counter = max(send[peer].next_counter, floor + 1)
    else:                                    forward(plain)

replay_ok(r, c):
    if c <= r.highest - W:                            return false   # too old
    if c > r.highest:                                 return true    # new
    return r.window bit (r.highest - c) is not set                   # late but unseen

block_end(c):  return ceil(c / B) * B
```

`reject(reason)` writes an event log entry (R5) and returns `REJECTED, reason` without changing any record. `refuse_start(reason)` writes `STARTUP_REFUSED reason` to the event log and stops the proxy; the operator recovers by re-enrolling (Section 11.3).

### 7.2 Normal sequence

```mermaid
sequenceDiagram
    participant G as GCS software
    participant P as GCS proxy
    participant L as Link
    participant D as Drone 1 proxy
    participant A as Autopilot
    G->>P: COMMAND_LONG return to launch (45 bytes)
    Note over P: next_counter 1042, reserved_until 1280, no save needed
    P->>L: protected frame, counter 1042 (65 bytes)
    L->>D: protected frame, counter 1042
    Note over D: 1042 is above highest 1041, tag valid, floor 1280 already saved
    D->>A: original COMMAND_LONG
    A-->>D: COMMAND_ACK accepted
    D-->>P: protected ACK, drone counter 5310
    P-->>G: COMMAND_ACK accepted
```

*Figure 4. Normal sequence: one command from the GCS software to the autopilot and its acknowledgment back.*

### 7.3 Interrupted sequence 1: the acknowledgment is lost

```mermaid
sequenceDiagram
    participant G as GCS software
    participant P as GCS proxy
    participant D as Drone 1 proxy
    participant A as Autopilot
    G->>P: return to launch
    P->>D: counter 1042
    D->>A: command (drone switches to return to launch)
    A-->>D: ACK
    D--xP: protected ACK lost on the link
    Note over G: no ACK, GCS software retries (MAVLink confirmation = 1)
    G->>P: return to launch, retry
    P->>D: counter 1043 (a new frame, not a replay)
    D->>A: command (already returning, so nothing changes)
    A-->>D: ACK
    D-->>P: protected ACK
    P-->>G: ACK accepted
```

*Figure 5. Interrupted sequence: the acknowledgment is lost and the GCS software retries with a new counter.*

The retry is a new message from the GCS software, so it gets a new counter and is accepted. Frame 1042 itself is never accepted twice, so C2 still holds. The command is safe to repeat because the autopilot is already in return-to-launch mode.

### 7.4 Interrupted sequence 2: the drone proxy restarts

```mermaid
sequenceDiagram
    participant P as GCS proxy
    participant D as Drone 1 proxy
    participant X as Attacker
    Note over D: had accepted up to 1042, floor 1280 saved, then restarts
    D->>D: on_start, highest = floor = 1280
    D->>P: RESYNC floor 1280 (protected, new drone counter)
    Note over P: next_counter = next_counter jumps from 1043 to 1281
    X->>D: replay of counter 1042
    Note over D: 1042 is at or below the floor, REJECTED REPLAYED
    P->>D: next command, counter 1281
    Note over D: 1281 is above 1280, accepted
```

*Figure 6. Interrupted sequence: the drone proxy restarts, rejects a replayed command, and resyncs with the GCS proxy.*

Without the saved floor, the drone would accept the replay of 1042 after the restart (test T9 in Section 9.2). Without RESYNC, the drone would also reject the GCS's next real messages (1043 to 1280) until the GCS passed the floor.

**If the counter file is lost.** In Assignment 5 the drone started from zero and accepted the replay. Now it refuses to start. The operator enrolls a new key for that drone only; the GCS reloads it; the drone starts with fresh counters under the new key, and the recorded frame fails the tag check (TS3, file lost, in Section 10.4). The other drones keep working throughout.

**Implemented:** the pseudocode is implemented in `SecureEndpoint` and `enrollment.py`, with one lock per endpoint. Both restart cases were observed in TS3 (Section 10.4).

### 7.5 Overlap and retries

- **Two copies of the same frame at once** (a radio duplicate, or a replay sent while the real frame is arriving): the replay check and the update of `highest` and `window` happen inside one lock per sender, so only the first copy can pass. The second sees its bit already set and is rejected as `REPLAYED`.
- **Frames from different drones at the same time:** each drone has its own records and lock, so they do not block each other.
- **A frame that fails authentication** never reaches `record()`, so a forged frame with a high counter cannot push `highest` forward and block real messages.
- **Retries from the GCS software** are new messages with new counters (Section 7.3). The proxy does not try to detect them; MAVLink's `confirmation` field and the autopilot handle repeated commands.

---

## 8 Failures and security

### 8.1 Adverse scenarios

| ID | Scenario | What stays saved | What the caller observes | Recovery or response |
| --- | --- | --- | --- | --- |
| S1 | **Lost frame or lost acknowledgment** on the radio | All records unchanged on the side that did not receive it | GCS software sees no ACK and retries | Retry gets a new counter and is accepted (Section 7.3); a duplicate copy is rejected as `REPLAYED` and logged |
| S2 | **Drone proxy restarts** during a flight | `restart_floor` and `reserved_until` in `counters.json`; key file | A short gap in telemetry; old counters are rejected | On startup, counters resume above the saved values and RESYNC moves the GCS past the floor (Section 7.4) |
| S3 | **Counter file cannot be written** (storage full or damaged) | Last good `counters.json` (atomic write) | Sender: `STORAGE_FAILED` and the frame is not sent. Receiver: the frame is rejected | The proxy stops sending protected frames rather than risk reusing a counter (D3). If commands stop, the autopilot's own link-loss failsafe (for example, return to launch) takes over |
| S4 | **Link down for a long time**, then back | Nothing changes; no state depends on time | Telemetry stops; autopilot failsafe may trigger | Counters continue where they were; no new handshake is needed. Frames older than the window are rejected, which is correct |
| S5 | **Counter file lost, damaged, or replaced by an old copy** | `keys.json`; nothing else can be trusted | The proxy does not start; `STARTUP_REFUSED` and the reason in `events.log`; commands to that drone are not acknowledged | Enroll a new key for that drone on the ground (`enroll.py --replace`), reload it at the GCS, start the proxy. Never copy an old `counters.json` back |

The proxies never control the drone's flight. If protected messages stop for any reason, the autopilot falls back to its normal link-loss behavior, so the drone is never left uncontrolled.

### 8.2 Misuse cases

| ID | Misuse | Response |
| --- | --- | --- |
| M1 | **An attacker records a valid command and replays it later**, including right after a drone restart | Rejected as `REPLAYED` by the window or the restart floor (D4, D5). Logged with the counter, so the operator can see repeated attempts |
| M2 | **An attacker sends many forged frames** with high counters to fill the link or push the counter forward | Each fails authentication and changes nothing (Section 7.5). The log notes them. The radio capacity they use is not prevented; jamming is out of scope |
| M3 | **An attacker takes the key from a captured drone** and uses it to command another drone, or to pose as that drone | Rejected, because every drone has its own key (D2). The operator revokes the captured drone's key: the GCS then rejects its frames as `REVOKED` and stops sending to it, while the other drones keep working (TS6) |

**Status.** Observed in end-to-end tests: S2 and S5 (TS3), S3 (TS7), M1 (TS2, TS3), M2 (TS4), M3 (TS6). S1 is covered only as random loss in TS5 (lost commands counted as misses, no retry tested). S4 is not tested.

### 8.3 Scenario to demonstrate

The demonstrated scenario is **S2, a drone proxy restart**, run with three simulated drones: Drone 1's proxy restarts in the middle of a stream of commands, a command captured before the restart is replayed, the replay is rejected, the next real command is accepted, and no counter is reused. Its harder form, **S5**, runs the same restart with the counter file deleted (TS3 in Section 10.4).

---

## 9 Implementation and feasibility

### 9.1 Smallest implementation path

Each step adds one thing to a path that already runs from end to end.

| Step | What it adds | Depends on | Status |
| --- | --- | --- | --- |
| 1 | Protect and check one command with a fixed test key, in a stand-alone program | | Done in the experiment |
| 2 | Counter and 64-message replay window; event log of rejections | 1 | Done in the experiment |
| 3 | Attack tests T1 to T9 on a simulated link | 2 | Done in the experiment (Section 9.2) |
| 4 | Proxies pass plain MAVLink unchanged between a GCS and an autopilot | | Done with a test client and mock autopilot; real GCS software and SITL **blocked** |
| 5 | Turn on protection in the proxies; key file (R1) and enrollment step | 2, 4 | Done (v0.3) |
| 6 | Counter blocks saved to `counters.json` (R2, R3), RESYNC on startup; refuse to start without a matching file | 5 | Done (v0.3) |
| 7 | Three drones with separate keys through the link emulator; run TS1 to TS7 (Section 10) | 5, 6 | Done (v0.3) |
| 8 | Replace the stand-ins with ArduPilot SITL and real GCS software | 4 | **Blocked**; first Semester II milestone (Section 11.5) |

Steps 4 and 5 are the walking skeleton: one command goes from GCS software to an autopilot through both proxies. Step 6 is the part the correctness rule depends on after a restart.

### 9.2 Feasibility experiment: can replay protection work on an unreliable link?

**Question.** Can a counter-based replay check reject every replayed command (C2) without rejecting valid messages when packets are lost or arrive late, and does it still work after the drone restarts?

**Why this uncertainty.** Section 3 named C2 as the deciding question. If replay protection either let replays through or rejected good messages on a poor radio, approach C would not be usable, and the architecture would need a different design.

**Procedure.** I wrote a small stand-alone Python test program that builds MAVLink 2 frames following the MAVLink serialization rules [10] and runs each approach through the same tests on a simulated link, with a fixed random seed (20261119) so the results repeat exactly.

1. Capture a valid RETURN_TO_LAUNCH command, let five more messages pass, then resend it (T4).
2. Send 1,000 attitude messages with 10% randomly lost (T7).
3. Send 1,000 attitude messages where 5% swap places with the next one, so they arrive late (T8).
4. Restart the drone-side checker, once with its counter kept only in memory and once with it saved, then resend a command captured before the restart (T9).

I ran this for no protection (A), signing (B), and approach C with a strict counter (C1) and with a 64-message window (C2).

**Evidence.** Results of the run:

| Test | A. None | B. Signing | C1. Strict counter | C2. 64-message window |
| --- | --- | --- | --- | --- |
| T4 Replayed command rejected | FAIL (accepted) | PASS | PASS | PASS |
| T7 Valid messages wrongly rejected at 10% loss | 0 of 897 | 0 of 897 | 0 of 897 | 0 of 897 |
| T8 Valid messages wrongly rejected when 5% arrive late | 0 of 1,000 | 47 of 1,000 | 47 of 1,000 | 0 of 1,000 |
| T9 Replay after restart, counter kept in memory | | | | FAIL (old command accepted) |
| T9 Replay after restart, counter saved | | | | PASS |

**Finding.** Replay protection is feasible, but only with two features I had not planned. A strict counter, like signing's strict timestamp, wrongly rejected 4.7% of valid messages when some arrived late; a 64-message window removed those errors and still rejected every replay. And if the drone forgets its counter on restart, an old command is accepted again. The same problem on the sender side would be worse: a counter that restarts at zero reuses nonces, which breaks ChaCha20-Poly1305 [9].

**Decision.** The design uses a 64-message replay window, and both proxies save their counters before using them (Sections 3.4 and 5.2). Saving counters became a requirement of the key and counter store. They are now saved in blocks of 256 (Section 6.2).

**Limits.** The link was simulated in software, not a radio; timing was not part of this test; and the restart was simulated by clearing the checker's memory. TS3 later repeated T9 by restarting the proxy from its saved files (Section 10.4).

### 9.3 Second check: bytes on the link (Q2)

Using the same test program and an assumed telemetry mix of 24 messages per second per drone, plus 20 manual-control messages per second for one hand-flown drone:

| Three drones on one shared 57.6 kbit/s channel | A. None | B. Signing | C. Selected |
| --- | --- | --- | --- |
| All autonomous | 46.9% | 63.1% | 71.9% |
| One flown by hand | 54.9% | 75.6% | 86.8% |

C meets Q2 when all drones fly autonomously but not when one is flown by hand, under the worst-case assumption that all drones share one channel. **Decision:** keep Q2 at 80% for now. If Q2 still fails with measured rates, test lower telemetry rates before changing the message format.

**Checked against the running code (Assignment 6).** I ran the same message mix through the real proxies on the emulated 57.6 kbit/s radio (TS5b). Link use was 54.9% without protection and 86.8% with it, the same as the table above. So the calculation and the prototype agree, and the frame sizes the calculation assumed are the ones the proxies actually send. What is still assumed is the telemetry mix itself, which must be replaced with ArduPilot's real rates in Semester II.

### 9.4 Working end-to-end path

The path runs on one computer, with every part in its own thread and its own UDP socket. Gray parts are stand-ins; blue parts are built; only protected frames cross the link.

```mermaid
flowchart LR
    C["Test GCS client<br/>(stand-in for GCS software)"]
    P["GCS-side proxy<br/>encrypts, counter, saved state"]
    L["Link emulator<br/>records and can replay frames"]
    D["Drone-side proxy<br/>checks, decrypts, saved state"]
    A["Mock autopilot<br/>(stand-in for ArduPilot SITL)"]
    C -- "plain command, 45 bytes" --> P
    P -- "protected, 65 bytes" --> L
    L -- "protected, 65 bytes" --> D
    D -- "plain command" --> A
    A -. "ACK" .-> D
    D -. "protected ACK" .-> L
    L -. "protected ACK" .-> P
    P -. "plain ACK" .-> C
    classDef built fill:#d9e2f3,stroke:#2f5496,color:#000
    classDef stub fill:#eeeeee,stroke:#7f7f7f,color:#000
    class P,L,D built
    class C,A stub
```

*Figure 7. The working end-to-end path. Solid arrows: the command. Dashed arrows: the acknowledgment.*

It supports requirement **F2** (a command reaches the drone and is acknowledged) while keeping **C2** (no command acted on twice). Run instructions are in [prototype/README.md](prototype/README.md): `pip install -r requirements.txt`, then `python run_end_to_end.py`.

**Code revision.** Prototype v0.3, git commit `c2ed630` on branch `Gaju`. Code fingerprint `e41fde4c1312`: the first 12 characters of the SHA-256 of [prototype/evidence/manifest.txt](prototype/evidence/manifest.txt), which lists the SHA-256 of every code file.

**How to reproduce.**

```text
git clone https://github.com/Gaju776/CSC-SeniorProjectI-Group2.git
cd CSC-SeniorProjectI-Group2 && git checkout c2ed630 && cd prototype
pip install -r requirements.txt                  # Python 3.9 or newer
python -m unittest discover -s tests -v          # 16 tests, under a second
python run_end_to_end.py                         # about 2 minutes; --quick for about 1 minute
```

The run ends with `REQUIRED TESTS: PASS` and writes its evidence to `prototype/evidence/` (Section 10.4). Timing values change a little between runs and computers; test results and link-use percentages do not. Full instructions: [prototype/README.md](prototype/README.md).

**CI check.** [.github/workflows/ci.yml](.github/workflows/ci.yml) installs the packages, runs the 16 unit tests, and runs the quick end-to-end tests on every push. Before pushing, I ran the same steps on a clean copy ([ci_local_run.txt](prototype/evidence/ci_local_run.txt)). On GitHub, **[Actions run #21](https://github.com/Gaju776/CSC-SeniorProjectI-Group2/actions/runs/49410845898) on commit `c2ed630` passed**: 16 of 16 unit tests OK, all seven required end-to-end tests PASS, exit code 0.

## 10 Testing and verification

### 10.1 Test specifications

The expected results were written before the tests ran. Every test runs in `run_end_to_end.py` on the end-to-end path (Figure 7), with fresh random keys enrolled first. "Observed" links to Section 10.4.

| ID | Checks | Setup and input | Expected result | Status |
| --- | --- | --- | --- | --- |
| TS1 | **Normal operation** (F1, F2, F3, C3) | Drone 1 enrolled; GCS sends RETURN_TO_LAUNCH; the autopilot then streams telemetry for 5 s (about 115 messages, 20 of them positions) | Drone switches mode; GCS receives the ACK; every position at the GCS matches the one the autopilot sent; neither the command nor the latitude can be found in the captured link bytes; no rejections | **Observed: PASS** |
| TS2 | **No command acted on twice** (C2, F5) | Capture a protected command. (a) Resend it 2 s later. (b) Intercept a new command and deliver two copies at once. (c) Restart the GCS proxy, then resend the first one | (a) and (c) rejected as `REPLAYED`; (b) exactly one copy executed; the GCS reuses no counter after its restart; each rejection logged | **Observed: PASS** |
| TS3 | **Drone proxy restart, S2** (C2, D3) | Three drones; 5 commands to each; restart drone 1's proxy from its files; replay a command recorded before the restart | Replay rejected; next real command acknowledged after RESYNC; drone 1 reuses no counter; drones 2 and 3 unaffected | **Observed: PASS** |
| TS3, file lost | **Counter file lost, S5** (C2, D3, D6) | Same, but drone 1's `counters.json` is deleted before the restart | Proxy refuses to start (`STARTUP_REFUSED COUNTER_FILE_MISSING`); replay not executed; after re-enrolling drone 1, the old frame fails the tag check and the next command is acknowledged; drones 2 and 3 unaffected | **Observed: PASS**. The same test **failed** in Assignment 5, before the fix |
| TS4 | **Altered and forged frames** (C1, M2) | 100 copies of a valid, not-yet-delivered frame with one bit changed in the encrypted part or tag; 100 frames made with a wrong key and very high counters | All 200 rejected as `AUTH_FAILED`; none executed; the next real command is still accepted, so `highest` did not move | **Observed: PASS** |
| TS5 | **Cost against the baseline** (Q1, Q2) | (a) 1,000 commands, no radio limits. (b) Three drones on an emulated 57.6 kbit/s radio (Section 10.2) | Added delay at most 50 ms at the 95th percentile (Q1); link use below 80% (Q2) | **Observed.** Q1 met without radio limits, **not met** under radio stress; Q2 **not met** |
| TS6 | **Per-drone keys and revocation** (F4, M3) | Three drones. Command to drone 2; deliver drone 2's frame to drone 1; revoke drone 3, then command it and let it send telemetry | Only drone 2 acts; drone 1 rejects drone 2's frame; GCS refuses to send to drone 3 and rejects its frames as `REVOKED`; drones 1 and 2 still work | **Observed: PASS** |
| TS7 | **Counter file cannot be written, S3** | Make the GCS's counter-file write fail, send a command, then let writes succeed again | Nothing sent and `STORAGE_FAILED` logged while writes fail; next command works afterwards | **Observed: PASS** |

### 10.2 Baseline and measurement method

- **Baseline:** the same path with the proxies passing plain MAVLink unchanged (approach A). Every cost is reported as the difference from this baseline, on the same computer, in the same run.
- **TS5a, no radio limits:** the test client sends one COMMAND_LONG, waits for its ACK, and times the round trip with `time.perf_counter`; 1,000 commands per mode after one warm-up command. This isolates the cost of the proxies' encryption and checks.
- **TS5b, emulated radio:** three drones share one 57.6 kbit/s channel (5,760 bytes per second, counting 10 bits per byte on a serial link). Each drone streams the assumed telemetry mix from Section 9.3 (24 messages per second); drone 3 is flown by hand (20 MANUAL_CONTROL messages per second); the GCS sends a heartbeat each second. Each mode is run twice for 20 s:
  - **Q2 run:** telemetry and manual control only, no loss. The emulator counts the bytes it sends each second; link use is the average of the whole seconds.
  - **Q1 run:** the same, plus a command to drone 1 every 0.25 s and 10% random loss. A lost frame still uses airtime. Delay is one way: from the client sending a command to the autopilot receiving it, on one clock. A lost command counts as a miss.
- **Why the Q1 run is a stress case.** The planned workload was one command every 5 s. I sent one every 0.25 s to get 80 samples in 20 s, which adds about 7% of link use with protection. It is a worse case than planned.

### 10.3 Requirements and tests

| Requirement | Records (Section 6) | Algorithm (Section 7) | Test | Status |
| --- | --- | --- | --- | --- |
| F1 Enroll a drone | R1, R6, rules D1, D2 | `enroll`, `on_start` | TS1 to TS7 (every test enrolls first); unit tests | **Supported** on the ground; enrollment over the air is out of scope |
| F2 Command delivered | R2, R4 | `protect`, `accept`, normal sequence 7.2 | TS1 | **Supported** with the mock autopilot |
| F3 Telemetry delivered | R2, R3 | same calls, opposite direction | TS1 | **Supported** for 20 positions; a 60 s run with real autopilot telemetry is still to do |
| F4 Up to three drones | R1 per drone | router, per-drone keys | TS3, TS6 | **Supported** |
| F5 Rejections logged | R5 | `reject`, `refuse_start` | TS2, TS3, TS4, TS6, TS7 | **Supported** |
| C1 No altered or forged command | R4 tag | `AEAD_decrypt` before `record` | TS4, TS6 | **Supported** |
| C2 No command twice | R3, rules D4, D5, D6 | `replay_ok`, lock, restart floor, startup check | TS2, TS3 (both forms) | **Supported**, including after a lost counter file |
| C3 Content unreadable | R4 | `AEAD_encrypt` | TS1 (command and latitude not found in captured bytes) | **Supported** for those fields; no attempt with a full MAVLink decoder yet |
| Q1 Added delay at most 50 ms (95th percentile) | | | TS5a, TS5b | **Not supported** on a busy shared radio (65 ms added); met without radio limits (0.18 ms) |
| Q2 Link use below 80% | R4 size | | TS5b | **Not supported** with one drone flown by hand (86.8%); met with all drones autonomous by calculation (71.9%) |

**Work needed for the unsupported requirements.** Q1 and Q2 need the same work: lower the load on the shared radio and measure again. The first options are lower telemetry rates for the drones that fly autonomously, or a separate channel for the hand-flown drone. Both must then be tested with ArduPilot SITL's real telemetry rates, not my assumed mix (Section 11.5, milestones M1 and M2).

### 10.4 Results

All runs: prototype v0.3, commit `c2ed630`, one computer (Linux, x86-64, Python 3.13), everything on localhost. Raw evidence: [run_log.txt](prototype/evidence/run_log.txt), [e2e_results.json](prototype/evidence/e2e_results.json), and each proxy's files under [evidence/state/](prototype/evidence/state/). Keys are removed from the saved `keys.json` files.

**Correctness tests.**

| Test | Expected | Observed | Result |
| --- | --- | --- | --- |
| TS1 normal | ACK, mode RTL, data matches, nothing readable | ACK in 3.3 ms (first command, including setup); mode RTL; 20 of 20 positions identical; 65-byte frame against 45 plain; command and latitude not found in captured bytes; no rejections | **PASS** |
| TS2 replays | (a), (c) rejected; (b) one copy executed | (a) not executed; (b) executed once; (c) not executed; no GCS counter reused after its restart; 3 `REPLAYED` lines in the [drone log](prototype/evidence/state/ts2/drone1/events.log) | **PASS** |
| TS3 restart, saved counters | Replay rejected; next command works; no reuse | Replay of counter 5 rejected; GCS moved to counter 258 after RESYNC; drone floor 512; no counter reused; drones 2 and 3 acknowledged | **PASS** |
| TS3 restart, counter file lost | Refuse start; recover with a new key | `STARTUP_REFUSED COUNTER_FILE_MISSING`; replay not executed; after the new key, the old frame was rejected as `AUTH_FAILED` ([drone log](prototype/evidence/state/ts3_lost/drone1/events.log)); next command acknowledged; drones 2 and 3 acknowledged | **PASS** |
| TS4 altered and forged | 200 rejected, `highest` unchanged | 0 executed; 200 `AUTH_FAILED`; next real command acknowledged | **PASS** |
| TS6 per-drone keys, revocation | Only the right drone acts; revoked drone cut off | Command to drone 2 executed only by drone 2; drone 2's frame rejected by drone 1; GCS refused to send to drone 3 and rejected its frames as `REVOKED` ([GCS log](prototype/evidence/state/ts6/gcs/events.log)); drones 1 and 2 still acknowledged | **PASS** |
| TS7 storage failure | Nothing sent; recovers | Command not sent, no counter used, `STORAGE_FAILED` logged ([GCS log](prototype/evidence/state/ts7/gcs/events.log)); next command acknowledged once writes worked | **PASS** |

**The Assignment 5 failure, before and after.** In Assignment 5, the same restart with the counter file deleted let the replayed command execute, and the drone reused counters 1 to 3 under the same key ([evidence at commit `94a977c`](https://github.com/Gaju776/CSC-SeniorProjectI-Group2/blob/94a977c/prototype/evidence/state/ts3_nofile/gcs/events.log)). With v0.3 the proxy refuses to start, and recovery uses a new key, so no counter is ever reused under one key.

**TS5a: cost of the proxies, no radio limits** ([benchmark.csv](prototype/evidence/benchmark.csv)).

| | Baseline | Protected | Added by protection |
| --- | --- | --- | --- |
| Commands sent / acknowledged / timed out | 1,000 / 1,000 / 0 | 1,000 / 1,000 / 0 | |
| Round trip, median | 0.220 ms | 0.312 ms | 0.092 ms |
| Round trip, 95th percentile | 0.274 ms | 0.454 ms | 0.180 ms |
| Bytes on the link per command and ACK | 60 | 100 | 40 |

**TS5b: three drones on one emulated 57.6 kbit/s radio, one flown by hand** ([radio_load.csv](prototype/evidence/radio_load.csv)).

| | Baseline | Protected | Target | Result |
| --- | --- | --- | --- | --- |
| Q2 run: link use (average) | 54.9% | **86.8%** | below 80% | **Not met** |
| Same, calculated in Section 9.3 | 54.9% | 86.8% | | Calculation confirmed |
| Q1 run: link use (average) | 58.9% | 93.4% | | |
| Q1 run: commands arrived | 67 of 80 | 70 of 80 | | 10% loss on each frame |
| Q1 run: one-way delay, median | 9.0 ms | 40.8 ms | | |
| Q1 run: one-way delay, 95th percentile | 19.5 ms | 84.3 ms | added at most 50 ms | **Not met: 64.8 ms added** |

**What the results mean.**

- **Encryption itself is cheap.** Without radio limits it adds about 0.1 ms, which is small next to the 50 ms target.
- **The radio is the problem.** Protection adds 32 bytes to every frame. With three drones and one flown by hand, that takes the shared radio from 55% to 87% busy. On a link that busy, frames wait in line, so the added delay jumps to about 65 ms at the 95th percentile.
- **The calculation was right.** The measured link use matches Section 9.3 exactly, which answers the open question of whether my bandwidth numbers match what the code really sends.

**What the results do not show.** The radio is emulated: it models only bandwidth, loss, and queueing, not interference or a real radio's timing. The telemetry rates are my assumed mix, not ArduPilot's. Everything ran on one fast computer, not a flight controller. The Q1 run used a heavier command rate than planned (Section 10.2), and timing values change a little between runs: the quick CI run measured 60.8 ms added for the same case.

## 11 Operation, maintenance, and future work

### 11.1 Main risks

| Risk | Effect | Response |
| --- | --- | --- |
| A shared slow radio is too full (Q2) | Observed: 86.8% link use with one drone flown by hand, and 65 ms added delay under stress (Section 10.4) | Semester II milestone M2: lower autonomous telemetry rates or give the hand-flown drone its own channel, then measure again |
| The stand-ins behave differently from ArduPilot and real GCS software | Results may change once the real software is connected | Milestone M1 connects ArduPilot SITL first, before any new feature |
| Counter file lost or damaged | Implemented response: the proxy refuses to start; that drone is re-keyed on the ground (S5) | Keep it tested in CI (TS3, file lost) |
| Mistakes in my own message format | A weakness the tests do not find | All cryptography comes from the `cryptography` library; nonce rule from RFC 8439 [9]; ask for an outside review of Sections 6 and 7 |
| A drone is captured with its key | Its key can be used to read and fake that drone's traffic | Revocation is implemented (TS6); other drones are not affected, because every drone has its own key |

### 11.2 Maintenance considerations

- **Keys:** `keys.json` is created with file mode 600 and must stay readable only by the operator account. Keys never go into the repository; the evidence copies have them removed.
- **Message format changes:** the frame has no version field. Any change must use a new header flag value, so old and new proxies can tell frames apart (see the change in 11.4).
- **Library updates:** keep the `cryptography` package up to date for security fixes, and run CI after every update.
- **Log size:** `events.log` grows with every rejection and needs rotating, especially under forged traffic (M2): TS4 wrote 200 lines in under a second.
- **MAVLink changes:** the proxy treats the payload as opaque bytes, so new MAVLink messages need no proxy change. Routing reads only COMMAND_LONG and MANUAL_CONTROL target fields; other messages from the GCS, such as its heartbeat, go to every enrolled drone, each copy under that drone's own key. Messages aimed at one drone in other ways would need a routing change.

### 11.3 Startup, diagnosis, and recovery

These steps match prototype v0.3. File names are per proxy state folder (`gcs/`, `drone1/`, and so on).

**Startup.**

1. Install Python 3.9 or newer, then run `pip install -r requirements.txt` in the `prototype` folder.
2. On the ground, enroll each drone once: `python enroll.py --gcs state/gcs --drone state/drone1 --id 1`. This writes `keys.json` and `counters.json` on both sides.
3. Start the drone-side proxies first, then the GCS-side proxy. Each one checks its files and then sends RESYNC.
4. Send one command and check that it is acknowledged and that no new line appears in either `events.log`.

**Diagnosis.** The first place to look is always `events.log`. Each line has the time, the peer, the counter, and a reason.

| What you see | Likely cause | What to do |
| --- | --- | --- |
| Proxy exits; `STARTUP_REFUSED COUNTER_FILE_MISSING`, `_DAMAGED`, or `_WRONG_KEY` | Counter file lost, corrupted, or copied from another machine or an old backup (S5) | Re-key that drone: `enroll.py ... --id N --replace`, reload or restart the GCS proxy, start the drone proxy. Never copy an old `counters.json` back |
| Commands not acknowledged after a restart, no new log lines | The other side missed RESYNC | Restart the proxy that restarted last; it sends RESYNC again |
| Occasional `REPLAYED` lines | Radio duplicates, or a replay attempt | No action unless they repeat; a steady stream suggests an attacker recording and resending |
| Many `AUTH_FAILED` lines | Wrong key on one side, or forged frames (M2) | Check that both sides were enrolled together (the `key_id` values in `counters.json` match); if they do, treat it as an attack and report it |
| `REVOKED` lines | A revoked drone is still transmitting | Expected after revocation; if it was revoked by mistake, enroll it again |
| `STORAGE_FAILED` | Storage full or damaged (S3) | Free space or replace the storage; nothing is sent until it can be saved, and the autopilot's link-loss failsafe covers the drone meanwhile |

**What stays saved.** Keys (`keys.json`), the counter reservations and restart floors (`counters.json`), and the log. Counters in memory and the replay window are lost on a restart, which is safe because startup resumes above the saved values.

### 11.4 One likely future change: changing keys during a flight

**Why it is likely.** Today a key changes only on the ground. A long mission, or a suspicion that a key leaked, would need a key change over the air. This is the first Semester II feature after the radio problem.

**Proposed design.** Each key gets a number, its epoch. The GCS sends a protected `REKEY` message with the new key, encrypted under the current key; the drone answers `REKEY_ACK`; both switch, and keep the old key for a short time for frames already on the way.

| Part affected | Effect |
| --- | --- |
| **Components** | New rotation step in the GCS proxy (starts and retries REKEY, decides when to drop the old key). The drone proxy accepts REKEY. Enrollment stays for first keys and recovery |
| **Interfaces** | Two new internal messages, `REKEY` and `REKEY_ACK`, like RESYNC. `protect` takes the epoch from the key table; `accept` picks the key from the frame's epoch. New error `UNKNOWN_EPOCH` |
| **Data** | R1 gets `epoch` and an `old_key` with an expiry time. `counters.json` keeps counters and `key_id` per (peer, epoch). R4, the frame, gets a 1-byte epoch: 33 bytes added instead of 32, so Q2 rises from 86.8% to about 88% in the hand-flown case. This is also the version field the format lacks (11.2) |
| **Tests** | New: rotation in the middle of a command stream; REKEY or REKEY_ACK lost (10% loss); a restart during rotation; a replay from the old epoch after the switch; a captured old key after rotation. TS1 to TS7 must still pass, with epoch 0 |

**Risk.** A rotation that half-finishes could leave the two sides with different keys. The design must keep the old key until the drone confirms, and must have a test for a restart at each step.

### 11.5 Semester II milestones

| # | Milestone | Depends on | Completion criterion |
| --- | --- | --- | --- |
| M1 | Replace the mock autopilot and test client with ArduPilot SITL and real GCS software | Installing SITL (blocked this semester) | TS1 to TS7 pass with SITL and one real GCS program; telemetry rates measured from SITL |
| M2 | Bring Q1 and Q2 back within target on a shared radio | M1 (real telemetry rates) | Three drones, one flown by hand: link use below 80% and at most 50 ms added at the 95th percentile, with the planned command rate and 10% loss |
| M3 | Change keys during a flight (Section 11.4) | M1 | The rotation tests in 11.4 pass; no frame accepted under a dropped key; no counter reused in any epoch |
| M4 | Scale to 5 and 10 drones | M2 | Link use and delay reported for 5 and 10 drones against the baseline, with the channel layout that M2 chose |
| M5 | Recovery after a lost link or drone, and revocation during a flight | M3 | Revoking one drone mid-flight does not interrupt the others; link-down and link-back tests (S4) pass |
| M6 (stretch) | Hand a drone from one GCS to another | M3, M5 | The drone is accepted by the new GCS and rejected by the old one, with no gap longer than the autopilot's failsafe time |

### 11.6 Risks and responsible design

- **Safety first, security second.** The proxy never controls the flight. When protected messages stop, for any reason, the autopilot's own link-loss failsafe takes over. Any Semester II change must keep this.
- **Honest claims.** This is a simulation on one computer with stand-in software. It is not a product and not ready for real flights. Results on a real radio and a flight controller may differ, and the document says so wherever a number appears.
- **Privacy.** Encrypting telemetry protects the operator's location and the people and places a mission covers. The event log stores only IDs, counters, and reasons, never message content.
- **Key handling.** Keys are created with the operating system's secure random source, stored with owner-only access, erased on revocation, and never committed. Test keys are random per run.
- **Dual use.** The work protects civilian drone teams from interference. It does not include ways to attack drones beyond the replay and forgery tests needed to check the design, and military systems remain out of scope (Section 1.6).
- **Availability trade-off.** Refusing to start after a lost counter file means one drone can be out of contact until it is re-keyed. I accepted this because the other choice, starting from zero, was shown to let an old command through (Section 10.4).

---

## 12 Revision history and references

### 12.1 Revision history

| Date | Change | Reason |
| --- | --- | --- |
| November 6, 2026 | First version: problem, stakeholders, workflow figure, evidence, scope, references. | Assignment 1. |
| November 13, 2026 | Moved to the twelve-section course structure; scope moved into Section 1.6; figure moved to `assets/`. | Match the course template and handbook. |
| November 13, 2026 | Narrowed the six-week scope to one protected command path with a normal and a replay case. | Writing testable requirements showed the earlier scope could not be finished. |
| November 13, 2026 | Added Section 2 (requirements) and a draft of Section 3 (alternatives). | Assignment 2. |
| November 22, 2026 | Completed Section 3 with a selection and two decision records; added Sections 4 and 5 with context and architecture views, a component table, and the OP-1 contract; started Section 9 with the implementation path, the replay experiment, and a bandwidth check. | Assignment 3. |
| November 22, 2026 | Updated the Section 3.2 comparison with measured results; added evidence notes to Q1 and Q2 in Section 2.3. | Keep sections consistent with the experiment. |
| November 30, 2026 | Added Section 6 (records, persistence, rules), Section 7 (pseudocode, three sequences, overlap), Section 8 (adverse scenarios and misuse cases), Section 10 (test plan, baseline, traceability), and Section 11 (risks and maintenance); refined Section 9.1 with dependencies. | Assignment 4. |
| November 30, 2026 | Resolved the Section 5.2 open items: counter blocks, RESYNC after restart, key record format, new `STORAGE_FAILED` and `UNKNOWN_SENDER` errors. | The data design answered questions left open in Assignment 3. |
| December 7, 2026 | Built the end-to-end path (prototype v0.2) with tests, CI workflow, and evidence; added Sections 4.5, 9.4, 10.4, 11.3; marked built, simulated, incomplete, and blocked parts in Sections 4 to 9. | Assignment 5. |
| December 7, 2026 | CI: [GitHub Actions run #12](https://github.com/Gaju776/CSC-SeniorProjectI-Group2/actions/runs/47946265586) of `.github/workflows/ci.yml` on commit `94a977c` **passed**: 9 of 9 unit tests OK; quick end-to-end run `REQUIRED TESTS: PASS` (TS1 PASS, TS3 with saved counters PASS, TS3 without the counter file FAIL as expected); 0.064 ms median added by protection on the CI machine. | Record of the CI check. |
| December 14, 2026 | Prototype v0.3 (commit `c2ed630`): counter file created at enrollment and tied to its key; proxy refuses to start without a matching file; enrollment, re-key, and revoke; `STORAGE_FAILED` returned instead of raised; three drones on the path; link emulator with a shared 57.6 kbit/s limit; tests TS2, TS4, TS6, TS7 added and TS3 run in both forms; 16 unit tests. | Assignment 6: fix the most important prototype problem from Assignment 5, and test the remaining planned tests. |
| December 14, 2026 | First measurement on an emulated radio: Q2 not met (86.8%), Q1 not met under stress (64.8 ms added); calculation in Section 9.3 confirmed. Updated Sections 2.3, 3.3, 9.3, 10, 11.1. | Report actual results, including the unsuccessful ones. |
| December 14, 2026 | Added status labels; R6 and rule D6; scenario S5; enrollment and startup checks in the pseudocode; Section 10.3 with status and remaining work; completed Section 11 (diagnosis, one future change, Semester II milestones, responsible design); removed the leftover placeholder in 11.4. | Assignment 6: complete and reconcile all twelve sections. |
| December 14, 2026 | CI: [GitHub Actions run #21](https://github.com/Gaju776/CSC-SeniorProjectI-Group2/actions/runs/49410845898) on commit `c2ed630` **passed**: 16 of 16 unit tests OK; all seven required end-to-end tests PASS; quick radio run 86.8% link use with protection, 60.8 ms added at the 95th percentile. | Record of the CI check. |

### 12.2 Response to feedback

| Feedback received | What I changed | Where | Status |
| --- | --- | --- | --- |
| Narrow the project scope | Six-week work limited to one protected command path for one GCS and up to three simulated drones | Section 1.6 | Done |
| Define measurable performance criteria | Requirements with IDs and acceptance checks; targets Q1 and Q2; tests T1 to T9 with recorded results | Sections 2 and 9.2 | Done; Q1 and Q2 values still proposed |
| Compare existing approaches before selecting one | Four approaches compared against the same requirements, then a selection backed by measured results | Sections 3.2 to 3.5 | Done |
| Measure bandwidth, latency, packet loss, and processing as the fleet grows | Bytes and link time per message, link use for three drones, behavior at 10% loss | Sections 3.2, 9.2, 9.3 | Partly done: processing on real hardware and measured telemetry rates are still open |
| Cover both autonomous and manually piloted operation | Q1 targets manual control; bandwidth checked for all-autonomous and one-hand-flown cases | Sections 2.3, 9.3 | Done |
| Check behavior when a link drops, a drone reboots, or keys change | Restart tested end to end, including a lost counter file; storage failure tested; re-key and revoke on the ground built and tested | Sections 6, 7.4, 8.1, 10.4 | **Partly done.** Key changes during flight **deferred** to Semester II (11.4, M3); link down and back (S4) not tested |

**Feedback on the prototype and its report, and what changed.**

| Feedback received | What I changed | Where | Status |
| --- | --- | --- | --- |
| Strengthen nonce management, replay protection, and frame validation | A proxy can no longer start from unknown counters (rule D6); 100 altered and 100 forged frames tested; frames with a wrong length now rejected as `MALFORMED` | Sections 6.3, 7.1, 10.4 (TS3, TS4) | Done |
| Develop key provisioning, per-drone keys, rotation, revocation, and recovery after restarts or a compromised drone | Enrollment with per-drone random keys; re-key; revocation; recovery from a lost counter file by re-keying | Sections 6.1, 6.2, 7.1, 8.1 (S5, M3), 11.3 | **Partly done:** all on the ground. Rotation during flight **deferred** (11.4, M3) |
| Integrate the proxies with a GCS environment and an autopilot simulator | Not done: ArduPilot SITL is still not running on my laptop | Section 4.5, 9.1 step 8 | **Deferred** to Semester II as M1, the first milestone, because every later result depends on it |
| Test under realistic conditions: bandwidth limits, latency, jitter, packet loss, several drones | Three drones on an emulated 57.6 kbit/s radio with 10% loss; delay and link use measured | Section 10.2, 10.4 (TS5b) | **Partly done:** jitter and real radio timing not modeled |
| Reconcile the reported bandwidth results with the outputs of the submitted scripts | Ran the same message mix through the real proxies; measured 54.9% and 86.8%, the same as the script's results | Section 9.3, 10.4 | Done |
| Show rejection of unauthorized and replayed commands, telemetry confidentiality, and recovery after interruptions or restarts | TS1 (telemetry not readable), TS2, TS3 both forms, TS4, TS6, TS7 | Section 10.4 | Done in simulation |
| Support the final design with measurable, reproducible results | Commit, code fingerprint, reproduction steps, CI run, and evidence files | Section 9.4 | Done |

**Unresolved items.** Q1 and Q2 on a busy shared radio (not met, M2); the published basis for the 50 ms limit (open question); ArduPilot SITL and real GCS software (blocked, M1); key changes during flight (deferred, M3); link down and back (S4, not tested); jitter and real radio timing (not modeled).

### 12.3 Assistance disclosure

I used Claude, an AI assistant, to help find sources, organize sections, edit wording, draw the figures and diagrams, check the pseudocode, and write the test program and the prototype code in Sections 9 and 10, including the v0.3 changes and the radio emulation. I ran the tests myself. I ran the test program, checked its results against the tables in this document, checked the cited sources, and can explain every part of this design.

### 12.4 References

**Starting source.** The MAVLink message signing guide [3] shows what existing protection does and what it leaves open. It authenticates messages with one shared key, but it does not encrypt them and does not define how keys reach the drone.

1. Y.-M. Kwon, J. Yu, B.-M. Cho, Y. Eun, and K.-J. Park, "Empirical Analysis of MAVLink Protocol Vulnerability for Attacking Unmanned Aerial Vehicles," *IEEE Access*, vol. 6, pp. 43203–43212, 2018. <https://scholar.dgist.ac.kr/handle/20.500.11750/9227>
2. PX4 Autopilot, "MAVLink Message Signing," *PX4 User Guide*. <https://docs.px4.io/main/en/mavlink/message_signing>
3. MAVLink Developer Guide, "Message Signing (Authentication)." <https://mavlink.io/en/guide/message_signing.html>
4. Z. Colton, A. Oracevic, and S. Dilek, "Timestamp Manipulation-Based GPS Spoofing Attacks on the MAVLink 2.0 Protocol for UAV Communication: An Empirical Study," University of Bristol. <https://research-information.bris.ac.uk/en/publications/timestamp-manipulation-based-gps-spoofing-attacks-on-the-mavlink-/>
5. A. Allouch, O. Cheikhrouhou, A. Koubaa, M. Khalgui, and T. Abbes, "MAVSec: Securing the MAVLink Protocol for Ardupilot/PX4 Unmanned Aerial Systems," in *Proc. International Wireless Communications and Mobile Computing Conference (IWCMC)*, June 2019. <https://cister-labs.pt/docs/mavsec__securing_the_mavlink_protocol_for_ardupilot_px4_unmanned_aerial_systems/1504/>
6. E. Rescorla, H. Tschofenig, and N. Modadugu, "The Datagram Transport Layer Security (DTLS) Protocol Version 1.3," IETF RFC 9147, April 2022. <https://www.rfc-editor.org/rfc/rfc9147.html>
7. National Institute of Standards and Technology, "NIST Finalizes 'Lightweight Cryptography' Standard to Protect Small Devices" (NIST SP 800-232), August 2025. <https://www.nist.gov/news-events/news/2025/08/nist-finalizes-lightweight-cryptography-standard-protect-small-devices>
8. Defense One, "US Drones May Soon Run on Open-Source Software," May 2019. <https://www.defenseone.com/technology/2019/05/us-drones-may-soon-run-open-source-software/156699/>
9. Y. Nir and A. Langley, "ChaCha20 and Poly1305 for IETF Protocols," IETF RFC 8439, June 2018. <https://www.rfc-editor.org/rfc/rfc8439.html>
10. MAVLink Developer Guide, "Packet Serialization." <https://mavlink.io/en/guide/serialization.html>
11. ArduPilot Dev Team, "SITL Simulator (Software in the Loop)." <https://ardupilot.org/dev/docs/sitl-simulator-software-in-the-loop.html>
