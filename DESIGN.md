### Your Project Design

**Author:** Patience Divine Aimee IZERE  
**Course:** CSC 59866  
**Selected project and option:** Modeling, Analysis, and Control of Data Center Power Electronics Under AI Workload Dynamics  
**Current assignment:** 6  
**Monday commit deadline:** December 14, 2026, by 6:30 p.m. New York time  
**Monday presentation:** December 14, 2026, at 6:30 p.m. New York time  
**Last updated:** December 13, 2026  
**Document status:** Revised and Ready for Review  

---

#### Progress note
For Deliverable 6 this document is finalized: all twelve sections reconciled with the implemented `simulator/` package, Section 11 completed with startup/diagnosis/recovery, a concrete future-change analysis (battery recharge), Semester II milestones with dependencies and completion criteria, and responsible-design notes. Evidence status is unchanged from Deliverable 5 — T1–T5 all observed, hosted CI green (GitHub Actions run #1, 2026-12-06), benchmark ~0.8–1.2 s wall per 10 s run. Carried-forward limitations, now explicitly deferred rather than open: battery recharge (Semester II milestone 1), parameter sourcing/sensitivity (Semester II milestone 2), untuned trim gains, and the steady-state-only form of the F3 comparison. The design is ready to guide further implementation; the continuation plan is in Section 11.

**Open question (answered in Deliverable 5):** Does a delayed or lost power-budget message measurably increase budget exceedance and queued work compared with a fresh message? **Yes** — see Section 12 open-questions table and `results/t3-*`.

---

#### Contents
* [1 Problem research and scope](#1-problem-research-and-scope)
* [2 Requirements and system specification](#2-requirements-and-system-specification)
* [3 Alternatives and selected solution](#3-alternatives-and-selected-solution)
* [4 Architectural design](#4-architectural-design)
* [5 Component design and interfaces](#5-component-design-and-interfaces)
* [6 Data structure design](#6-data-structure-design)
* [7 Algorithm design and execution](#7-algorithm-design-and-execution)
* [8 Failures and security](#8-failures-and-security)
* [9 Implementation and feasibility](#9-implementation-and-feasibility)
* [10 Testing and verification](#10-testing-and-verification)
* [11 Operation maintenance and future work](#11-operation-maintenance-and-future-work)
* [12 Revision history and references](#12-revision-history-and-references)

---

#### 1 Problem research and scope

##### Problem and affected people
The rapid proliferation of artificial intelligence (AI) training clusters, hyperscale cloud facilities, and high-density compute infrastructure is driving unprecedented localized electricity demand spikes across electric power grids. While data centers represent some of the largest single-point electrical loads connected to transmission and distribution networks, grid operators do not directly observe or constrain the computing activity inside a facility. Instead, compute power demand ($\Delta P_{\text{compute}}$) is filtered, buffered, and reshaped by internal power conversion stages — alternating current to direct current (AC/DC) rectifiers, intermediate direct current to direct current (DC-DC) converters, fast closed-loop controllers, and local energy storage buffers such as Uninterruptible Power Supplies (UPS) — before reaching the Point of Common Coupling (PCC), the physical point where the facility connects to the utility grid.

Two gaps follow. First, grid planning and stability tools represent large loads with static models — constant impedance (Z), constant current (I), or constant power (P) "ZIP" models — that assume slow, smooth variation and cannot represent converter control loops or storage-buffer dynamics. Second, there is no fast coordination channel: a grid operator cannot tell a facility's workload scheduler "stay under this power budget right now," and the scheduler cannot see grid conditions. When a fast compute burst coincides with weak grid conditions, neither side has the information to prevent a problem. These gaps create operational risks for grid operators (ISOs/RTOs), data center facility engineers, utilities and regulators, and computing/AI system architects who design schedulers without electrical visibility.

##### Stakeholder impact analysis
The following table summarizes the primary challenges, operational failure risks, and the direction of this investigation for each affected stakeholder group.

| Stakeholder Group | Primary Challenge / Risk | Operational Consequence of Unmodeled Dynamics | How This Project Helps |
| ------ | ------ | ------ | ------ |
| **Grid Operators (ISOs / RTOs)** | No dynamic load models and no fast channel to constrain large facility ramps. | Incorrect voltage/frequency stability margins, unexpected protection-relay operation, and unpredicted transient oscillations — concerns documented for emerging large loads [7][8]. | Tests whether one reduced converter model predicts a different grid-facing voltage response than the static ZIP model operators use, and whether a delayed power-budget message changes scheduler behavior. |
| **Data Center Facility Engineers** | Uncharacterized interactions between compute bursts and internal power infrastructure. | Thermal stress on conversion stages, harmonic distortion, DC-bus voltage sags, and unexpected UPS trip events. | Identifies, in simulation, where a compute step produces the largest internal stress the grid model misses. |
| **Electric Utilities & Regulators** | Uncertainty during interconnection feasibility and impact studies. | Conservative interconnect limits, delayed approvals, or mandated load curtailment [7]. | Provides a small, inspectable model that could later support faster, better-founded interconnection studies. |
| **Computing / AI System Architects** | Job schedulers have no visibility into grid-side constraints. | Job delays, peak-power curtailment, or operational inefficiency when the grid pushes back. | Models the scheduler's decision under a power-budget message that can be fresh, delayed, or lost. |

##### Current workflow
Under current operational protocols, data center power interactions proceed through a sequence of uncoupled stages:

1. **Workload Dispatch:** AI cluster workload schedulers dispatch large parallelized jobs (synchronous GPU training steps or inference bursts), causing compute power to ramp by tens of megawatts within milliseconds to seconds.
2. **Internal Power Electronics Filtering:** The transient flows through AC/DC rectifiers and DC-DC converters under fast closed-loop control; UPS battery buffers engage to suppress DC-bus voltage dips.
3. **PCC Grid Point Injection:** The reshaped power reaches the utility grid at the PCC.
4. **Utility Grid Model Evaluation:** The operator evaluates stability using static ZIP load models, and any coordination with the facility (e.g., a power budget or curtailment request) happens through slow, manual processes — not a fast message the scheduler consumes.

**The Failure Point:** Static ZIP models ignore converter control loops and storage dynamics, so they cannot represent how a fast ramp actually appears at the PCC. And because there is no fast operator-to-scheduler channel, a facility can keep drawing a stale or excessive budget while grid conditions worsen. Whether a specific oscillation or curtailment follows from this interaction is a hypothesis this project will test in simulation — not an established result.

##### Operational workflow diagram

![Workflow diagram linking AI workload scheduling transients through multi-stage power electronics to PCC grid interface stability](images/ai_load_to_grid_workflow.png)

*Figure 1. Operational workflow linking AI cluster workload scheduling transients ($\Delta P_{\text{compute}}$), multi-stage converter regulation ($\Delta V$, $\Delta I$, $Z_{\text{in}}$), and utility Point of Common Coupling grid interface stability ($V_{\text{PCC}}$, $f_{\text{PCC}}$). The diagram shows where internal power conversion and the missing operator-to-scheduler coordination channel create the visibility gap.*

##### Concrete scenario (illustrative — not a documented event)
The following scenario is a teaching example with assumed parameters, included to make the difficulty concrete. Its specific numbers are illustrative and will be treated as assumptions until justified or measured:

A data center hosting a large GPU cluster begins a training iteration and its compute demand steps up by about 20 MW within a few milliseconds (assumed magnitude). The facility's converters and UPS buffer reshape the step, so the PCC sees a fast but smoothed power change plus a shifted input impedance. Meanwhile, the grid operator's security software represents the facility as a static ZIP load and — in the coordination gap this project studies — may send a reduced power budget to the facility's scheduler that arrives late or is lost entirely. In this illustrative chain, the scheduler keeps admitting jobs against a stale budget, the grid sees a larger effective step than planned, and voltage at the PCC dips enough to concern protection relays. Whether such an oscillation or relay operation would actually occur is exactly what the prototype will investigate; the 15 Hz oscillation, relay trip, and 40% curtailment in earlier drafts are hypothetical outcomes, not documented facts.

##### Evidence and assumptions

**Grounding Evidence:** What the sources actually establish:
* *Documented — converter/load modeling:* Pratt et al. (2007) evaluate data center and telco power delivery architectures, including AC/DC and DC distribution stages that reshape how compute demand reaches the facility boundary [[2](#2-pratt-a-kumar-p--aldridge-t-2007)].
* *Documented — impedance theory:* Middlebrook (1976) shows that converter control loops can produce negative incremental input resistance and resonance when source and load impedances interact [[1](#1-middlebrook-r-d-1976)]; Åström & Murray (2021) supply the state-space and feedback-control methods in Chapter 3: System Modeling [[6](#6-astrom-k-j-and-murray-r-m-2021)].
* *Documented — grid-operator concern:* Chapter 3 ofNERC's white paper on emerging large loads states that large loads can ramp "in seconds," stressing voltage and frequency regulation, and that operators need load ramp-rate information [[7](#7-nerc-2024)]. ESIG's 2026 report documents that large loads' rapid power changes can materially affect voltage stability [[8](#8-esig-2026)].
* *Reported — closest analog:* Al Kez & Foley (2025) model AI training load ramps on a modified New England test grid and report voltage depressions and frequency rate-of-change spikes near 0.4 Hz/s under high inverter-based-resource penetration [[9](#9-al-kez-d--foley-a-2025)]. This is a recent preprint, not an operational incident report.
* *Documented — standards:* IEEE 1547 and IEEE 2800 require dynamic modeling for inverter-based resources [[3](#3-ieee-power--energy-society-pes-2022)]; NSF's EPCL program funds this research area [[4](#4-us-national-science-foundation-nsf-2026)].
* *Not yet established:* No source I have found documents this exact failure sequence (AI training step → converter interaction → relay trip → curtailment) at a named facility. The scenario above is therefore labeled illustrative, and the simulation exists to test whether the mechanism is real.

**Explicitly Labeled Assumptions:**
* *Assumption 1 (Grid Interface):* The grid is a single-machine infinite-bus Thevenin equivalent (DC/averaged — no explicit 60 Hz dynamics in the prototype) with a stated short-circuit impedance; multi-bus effects are deferred to future integration work.
* *Assumption 2 (Prototype workload):* The prototype uses one deterministic load step with assumed magnitude and ramp time; full stochastic workload generation is deferred — Semester II milestone 3 covers only a simple two-mode workload.
* *Assumption 3 (Converter model):* High-frequency switching dynamics are cycle-averaged into a reduced state-space model; switching harmonics above the control bandwidth are out of scope.
* *Assumption 4 (Message channel):* The operator-to-scheduler budget message is delayed by a configurable fixed amount or dropped with a configurable probability; no real communication protocol is modeled.
* *Assumption 5 (Scenario parameters):* The 20 MW step, millisecond ramp, and any resulting voltage figures are illustrative placeholders, not measured values.

##### Six-week contribution (Semester I scope)
The bounded capability investigated this semester is a single end-to-end simulation with one interaction to study, one model to build, and one coordination condition that can fail:

1. **One load step, one converter model, one grid model:** a deterministic compute-power step passes through one reduced-order converter-plus-storage model into one fixed single-machine-infinite-bus grid model, producing the grid-facing voltage response $V_{\text{PCC}}(t)$.
2. **Baseline comparison:** the same step is also run through the static ZIP load model; the prototype reports peak voltage deviation and settling time for both, quantifying the modeling gap.
3. **One distributed interaction:** a grid-operator service decides whether to issue a reduced power-budget message to the facility workload scheduler; the message travels over a channel that can delay or drop it; the scheduler decides which queued jobs to admit under the latest received budget. The prototype reports budget exceedance and queued-work delay for fresh versus delayed/lost messages. These are two independent software participants making real decisions under a communication condition that can fail.

These capabilities map to requirements F1–F4, correctness rule C1, and proposed quality target Q1 in Section 2.

##### Semester II scope
Building on the working path, Semester II will extend the project toward the full research framework, in dependency order: battery recharge and energy management, parameter sourcing with a sensitivity sweep, a simple stochastic workload (Poisson arrivals or on/off bursts — not a full generator), `Z_{\text{in}}(f)` impedance-ratio analysis per Middlebrook [1], and an adaptive operator that reacts to simulated grid state — each added only after the single-step prototype is validated. A multi-bus grid benchmark (e.g., IEEE 9-bus) and full switching-level EMT validation are identified as future integration work for the completed prototype, not scheduled milestones.

##### Scoped contribution goal
The overarching project goal is a unified modeling, analysis, and control framework linking three thrusts: (1) reduced-order models of data-center power electronics that characterize how converters, control loops, and storage shape the load and impedance seen by the grid; (2) stochastic models of computing workloads capturing bursty, correlated demand; and (3) system-level analysis and control methods for grid stability under dynamic loads. The desired complete contribution of this two-semester project is a *validated slice of each thrust*, not completion of any one: a reduced converter-plus-storage model with sourced parameters and `Z_{\text{in}}(f)` analysis (thrust 1); a simple stochastic workload sufficient to exercise the coordination channel statistically (thrust 2); and message-channel delay/loss analysis of stability margins via the operator–scheduler loop (thrust 3). What remains — multi-stage converters, multi-bus grid simulation, switching-level EMT validation, production control synthesis, and real workload traces — is future integration work on the completed prototype, not part of the graded scope.

##### Explicit exclusions
To keep the project achievable, the following are deliberately excluded from Semester I (and mostly deferred to Semester II or identified as future integration work):

* Physical hardware, power-semiconductor fabrication, or real facility measurements.
* Stochastic workload generation (Markov processes, heavy-tailed bursts) — the prototype uses one deterministic step.
* Multi-stage converter modeling — the prototype uses one reduced converter-plus-storage model.
* Multi-bus or electromagnetic-transient grid simulation — the prototype uses one single-machine-infinite-bus model.
* Impedance sweeps, adaptive controllers, and market/protection-relay modeling.
* Thermal/CFD modeling of cooling and multi-year transmission planning.

---

#### 2 Requirements and system specification

The system specification defines observable behavior for the narrowed prototype: a simulation in which a deterministic facility load step flows through one reduced converter model into one fixed grid model, while a workload scheduler receives a power-budget message from an operator service over a channel that can delay or drop it. Requirements use stable IDs (F = functional, C = correctness, Q = quality) so later design and test sections can reference them.

##### Requirements specification

| Requirement ID | Required Behavior and Operational Conditions | Concrete Acceptance Check | Design and Test Reference |
| ------ | ------ | ------ | ------ |
| **F1** | The scenario runner accepts one configuration (baseline power, step magnitude, step time, run duration) and produces time series of grid-interface power $P_{\text{grid}}(t)$ and PCC voltage $V_{\text{PCC}}(t)$ for the dynamic model and, on the same input, for the static ZIP baseline. | Run the configured step; both models produce complete, aligned time series; report peak voltage deviation and settling time for each. | Sections 4–5; tests T1, T4 (observed) |
| **F2** | The reduced converter-plus-storage model solves its state equations under the injected step and produces bounded DC-bus voltages and currents with no numerical divergence. For reference case S (expected stable) it must settle; for reference case U (expected unstable) it must report non-settling or instability rather than force a settled result. | Inject the step for case S; verify $V_{\text{DC}}(t)$ settles within the stated band with no NaN or unbounded values. Inject case U; verify the program reports the expected instability (e.g., growing oscillation or non-convergence) instead of returning a settled trajectory. | Sections 5, 7; tests T1, T4 (observed) |
| **F3** | The comparison module computes peak voltage deviation and settling time at the PCC for the dynamic model and the ZIP baseline and reports the difference. | For the same step input, output a small table: $\Delta V_{\text{peak}}$ and $t_{\text{settle}}$ for each model plus their difference. | Sections 5–7; test T1 (observed — steady-state form, see note below) |
| **F4** | The budget-message channel delivers an operator-to-scheduler message containing a power budget (MW), a sequence number, and a timestamp, with configurable delay and loss probability. The scheduler admits queued work only within the latest received budget and reports budget exceedance (MW·s above budget) and queued-work delay. | Run the same workload twice — fresh message versus delayed/lost message — and verify the report shows the expected exceedance and queue-delay difference. | Sections 4–5; test T3 (observed) |
| **C1** | Correctness invariant: energy entering at the PCC approximately equals energy delivered to compute plus energy stored in or dissipated by the model, with all terms defined and signed (see energy check below), and all DC-bus voltages remain strictly positive. | Integrate simulated powers over one run; compute the relative imbalance defined below; assert $V_{\text{DC}}(t) > 0$ for all $t$. | Section 7; test T2 (observed) |
| **Q1 (Proposed)** | The full 10-second scenario (dynamic model, baseline, and both message conditions) completes in under 5 seconds of wall-clock time on a laptop-class machine. | Time the complete run; record machine and Python version. | Sections 9–10; **measured**: 0.8–1.2 s wall per 10 s run (~13.7k solver evaluations) — target met |

##### Reference cases and energy check

Because F2 asks whether a response settles, the tests need reference cases whose expected behavior is established *before* running — otherwise an unstable result could be physically meaningful rather than a software failure:

* **Case S (expected stable):** the nominal parameter set — documented converter parameters from published sources [1][6], the 20 MW step, and grid impedance 10 mH / 0.2 ohm. Expected behavior (stable settling) will be confirmed by an independent check first — the Middlebrook impedance-ratio criterion [1] and a hand-derived or eigenvalue check of the linearized model — and the acceptable settling band and tolerance will be stated before testing. Numeric voltage or settling values quoted in this document are now recorded measurements (`results/case-s`), not placeholders.
* **Case U (expected unstable):** an aggressive parameter variant — implemented as a battery power rating (15 MW) below the 20 MW step size, so the DC bus must collapse; the same mechanism the spike demonstrated (`v_dc → −607 kV`). The program must *report* the instability (growing oscillation, non-convergence, or violation of the C1 energy bound) rather than returning a forced settled trajectory. This verifies the tool does not mask physically meaningful instability.

**Energy check (C1) with explicit signed terms.** Over one run, define:

* $E_{\text{in}} = \int_0^T v_{\text{PCC}}(t)\, i_g(t)\,dt$ — energy entering the facility model **at the PCC** (positive when power flows into the facility). This is the implemented measurement point.
* $E_{\text{load}} = \int_0^T P_{\text{load}}(t)\,dt$ — energy demanded by the facility load profile (baseline + step + admitted job power).
* $E_{\text{batt}} = \int_0^T P_{\text{batt}}(t)\,dt$ — **signed** battery energy, positive on discharge: it is subtracted from demand, i.e. it plays the role of $-\Delta E_{\text{stored}}$ for the battery. Net discharge lowers the required input energy; net charge raises it.
* $E_{\text{loss}} = \int_0^T (1-\eta)\, v_{\text{PCC}}\, i_c\, dt + \Delta(\tfrac{1}{2}C_{\text{in}}v_{\text{PCC}}^2) + \Delta(\tfrac{1}{2}C_{\text{dc}}v_{\text{dc}}^2)$ — converter inefficiency plus stored-energy change in the two capacitors.

The implemented check is $E_{\text{in}} \approx E_{\text{load}} - E_{\text{batt}} + E_{\text{loss}}$, i.e., the relative imbalance $|E_{\text{in}} - E_{\text{load}} + E_{\text{batt}} - E_{\text{loss}}| / E_{\text{in}} < 0.01$ for runs with $E_{\text{in}} > 0$. **Important boundary note (added in Deliverable 5):** grid-side $I^2R$ and line-inductance terms are *excluded* because they sit upstream of the PCC measurement point — the Thevenin source supplies them, not $v_{\text{PCC}}\,i_g$. Including them double-counts and inflates the imbalance by roughly the line-loss fraction (~15% at these parameters), which was the dominant term in the spike's 14.9% figure. The check is skipped (not failed) for a run whose total input energy is zero.

**Inputs and outputs:** An ordinary example is a configuration with baseline compute power 40 MW, one step of +20 MW at $t = 2.0$ s, duration 10 s, grid impedance 10 mH / 0.2 ohm, and a budget message of 80 MW sent fresh at $t = 0$. Expected outputs (predictions, not measurements): $V_{\text{PCC}}(t)$ and $P_{\text{grid}}(t)$ for both models, a metrics table (peak deviation, settling time, difference), and a scheduler report (jobs admitted, exceedance MW·s, queued delay). An unsuccessful example is a configuration with a negative step magnitude, a non-positive budget, or a reversed time range; the tool must reject it with a clear validation error and produce no output files.

**Assumptions:** The grid is a single-machine infinite-bus Thevenin equivalent (DC/averaged, no explicit frequency) with the stated impedance (multi-bus deferred to future integration work). Converter parameters come from published values and are labeled as such. The step magnitude and ramp time are illustrative until measured or justified. The budget message uses a simple delay/loss model, not a real protocol. Only synthetic data is used.

**Constraints:** Python 3.x with open-source packages (NumPy/SciPy for the continuous model, SimPy or a simple event loop for the scheduler/message channel; spike developed on Python 3.14.0); no MATLAB/Simulink, PSCAD, or hardware. One student, 4–6 hours per week, fully offline. Scope is deliberately one step, one converter model, one grid model, one message type.

---

#### 3 Alternatives and selected solution

**Selected solution (Deliverable 3):** Approach 2 — one reduced converter-plus-storage model, one SMIB grid model, the static ZIP baseline as built-in reference, and a simulated budget-message channel between an operator service and a workload scheduler. The Section 9 feasibility experiment (run November 20) confirmed the reduced model produces a stable, bounded response for case S and correctly flags case U as nonphysical/unstable, so the selection stands; its caveats (battery SOC, energy-balance gap) are recorded there.

To meet Section 2 under the same requirements, three approaches were compared. The design challenge is fidelity versus tractability, plus adding a real communication condition without over-building.

##### Comparison of candidate approaches

| Approach and Source | Useful Behavior | Limitation | Evidence or Assumption | Comparison Against Requirements |
| ------ | ------ | ------ | ------ | ------ |
| **Approach 1: Static ZIP baseline, scheduler ignores operator messages** (current practice; Pratt et al. [2], NERC large-load concerns [7]) | Simple, fast, and exactly what grid studies assume; scheduler needs no message handling | Cannot represent converter dynamics or the effect of a delayed/lost budget; it is the reference the dynamic model is measured against | Documented incumbent practice [2][7] | **Observed (Deliverable 5):** the ZIP baseline satisfies F1's baseline side and C1 trivially and is the reference F3 measures against; it has no transient response by construction, so F2/F3's dynamic claims and all of F4 are outside its scope — the dynamic-vs-ZIP delta of +439.8 V (`results/case-s`) is the measured cost of the static approximation |
| **Approach 2: One reduced converter-plus-storage model + SMIB grid + budget-aware scheduler** (candidate; Middlebrook [1], Åström & Murray [6]) | Captures the dominant low-frequency converter/storage dynamics for one step, produces $V_{\text{PCC}}(t)$ and metrics, and adds exactly one message channel with delay/loss that the scheduler must handle | Averaged model cannot show switching harmonics; single step and single message type limit generality | Assumption: literature parameters representative; feasibility tested in the Section 9 spike and Deliverable 5 runs | **Observed (Deliverable 5):** F1–F4, C1, and Q1 all met on the recorded runs — T1–T5 in Section 10; caveats (per-scenario battery sizing, assumed parameters, steady-state-only F3) are documented limitations, not failures |
| **Approach 3: Full switching-level EMT simulation with detailed facility scheduling** (deferred reference; ESIG EMT testing context [8]) | Highest fidelity including switching transients and detailed plant controls | Requires specialized tools and runtimes far beyond a one-student semester; unnecessary for the grid-stability frequency range of the prototype | Documented as the high-fidelity end of practice [8]; not evaluated further | Would be expected to satisfy all requirements but is judged to **fail the semester constraint** on effort, not on a measured runtime; retained as a future-integration validation reference (not a Semester II milestone). This remains a judgment call, not a measurement — no EMT run was performed |

##### Analytical justification
The comparison verdicts were hypotheses until the Deliverable 5 benchmark ran; they are now observations recorded in Section 10. All three approaches were judged by one common test — the same 10-second scenario run end-to-end with recorded wall-clock time, peak voltage deviation, settling time, energy imbalance, and scheduler exceedance. Approach 2 met F1–F4, C1, and Q1 on that evidence (with documented limitations). Approach 1 remains the built-in baseline because the project's core question is "how wrong is the static model?" — the measured +439.8 V steady-state delta (`results/case-s`) is the quantified answer for this step. Approach 3 is documented only to show the fidelity ceiling we are deliberately not paying for this semester.

##### Decision 1
**Context and requirement:** How much converter detail does the prototype need to produce a trustworthy $V_{\text{PCC}}(t)$ for one step?  
**Options:** (a) static ZIP only, (b) one averaged converter-plus-storage state-space model, (c) full switched EMT model.  
**Decision and reason:** Option (b) — the ZIP model cannot answer the question by construction, and EMT exceeds the semester budget; the averaged model retains the control loops and storage dynamics that reshape low-frequency steps.  
**Consequences:** Fast enough for parameter sweeps and message-delay experiments; cannot represent switching harmonics — an accepted, documented limitation. The spike showed the averaged model is numerically stable for case S but that battery-only DC-bus regulation lets the battery supply energy indefinitely (212 MJ over 10 s in the spike); Deliverable 5 added the `e_batt` SOC state with tapered gating plus a DC-bus trim on the converter current reference — recharge control remains open work.  
**Status and revisit condition:** Accepted for Semester I; revisit if the full implementation shows the averaged model misses the dominant step response or remains numerically stiff under the final parameter set.

##### Decision 2
**Context and requirement:** How should the operator-to-scheduler coordination be modeled so it is distributed (independent participants, a message that can fail) without building a real protocol stack?  
**Options:** (a) scheduler reads budget directly from shared memory (not distributed), (b) a message channel with configurable delay and loss probability carrying {budget_mw, sequence_number, timestamp}, (c) a full telemetry protocol.  
**Decision and reason:** Option (b) — it is the smallest mechanism that creates a real communication condition (delay/loss) between two independent software participants, which is what the course's distributed-systems focus requires.  
**Consequences:** Adds a queue and staleness handling in the scheduler; does not model authentication, retries, or real network stacks — deferred.  
**Status and revisit condition:** Accepted for Semester I; revisit if reviewers require retry/idempotency semantics, which would move this toward the room-booking-style request/outcome pattern.

---

#### 4 Architectural design

The architecture has two clearly separated parts (Figure 2): a **distributed part** with two independent software participants and a failable message channel, and an **electrical part** — a single ODE system solved by NumPy/SciPy. Everything runs as one Python process on one laptop; the "distributed" property comes from independent state and a message that can be delayed or dropped, not from separate machines. The message channel is a simulation, not a real protocol stack.

![Architecture overview: operator service, budget message channel, workload scheduler on top; scenario runner coordinating load-step generator, reduced converter-plus-storage model, SMIB grid model, ZIP baseline, metrics and output artifacts below](images/architecture_overview.svg)

*Figure 2. Architecture overview (rendered from the editable Mermaid source `evidence/architecture_overview.mmd`). Top: the distributed interaction — the grid operator service issues power-budget messages on a configured schedule; the channel can delay or drop them; the workload scheduler independently decides which queued jobs to admit under the latest received budget, producing `P_admitted(t)`. Bottom: the electrical simulation — `P_admitted(t)` (the admitted job-power trace that joins the facility profile in `P_load`) flows through the reduced converter-plus-storage model into the SMIB grid model, and the *same* `P_admitted(t)` feeds the static ZIP baseline so the comparison isolates model difference, not input difference; metrics and saved artifacts are written by the scenario runner. All parts run in one Python process on one laptop; NumPy/SciPy are reused for the ODE solve and the scheduler/message timing uses a simple event loop (SimPy optional). Parts marked SIMULATED stand in for real utilities, facilities, grid, and converters; the code, solver, and files are real.*

##### Context view (external actors)

| External actor | Interaction with the system | Data exchanged |
| ------ | ------ | ------ |
| Project developer / researcher | Writes one scenario configuration file and reads saved results | Config in (JSON/YAML); time series, metrics, scheduler report out (CSV/JSON) |
| Grid operator (real-world role, simulated) | The operator *service* inside the prototype issues budget messages; no real utility system is contacted | `{budget_mw, sequence_number, timestamp}` messages |
| Workload scheduler (real-world role, simulated) | The scheduler *module* inside the prototype consumes budgets and emits admitted power | Admitted jobs and `P_admitted(t)` trace |

##### Architecture view — responsibilities, communication, state, placement

| Part | Responsibility | Communicates by | Saved state | Where it runs | Build / reuse / simulate |
| ------ | ------ | ------ | ------ | ------ | ------ |
| Scenario runner | Parse config; sequence the run; write artifacts | Function calls | None (orchestrator only) | Python process, laptop | **Built** (real code) |
| Load-step generator | Produce `P_load(t)` for one deterministic step | Function call returning a callable/array | None | Same process | **Built** (real code; trivial) |
| Operator service | Decide whether/when to issue a budget message — follows a **configured issuance schedule** (e.g., tighten budget at t = 2 s); it does not react to simulated grid state | Sends message object to channel; reads issuance schedule from config | Issued sequence numbers | Same process | **Built + simulated** (software module standing in for a real utility function; scripted, not feedback-driven — stated limitation) |
| Budget channel | Delay or drop messages per config; preserve order of delivered messages | FIFO queue of message objects | Queued, undelivered messages | Same process | **Built + simulated** (delay/loss model, not a real network/protocol) |
| Workload scheduler | Admit queued jobs within latest accepted budget; compute exceedance and queue delay | Receives messages from channel; exposes admitted-power trace | Job queue, latest accepted `{seq, budget}`, per-job admission state | Same process | **Built + simulated** (software module standing in for a real facility scheduler) |
| Reduced converter+storage model | Solve averaged state equations for one step (states: grid current, PCC voltage, converter current, DC-bus voltage, battery controller integrator, battery SOC `e_batt`, DC-bus trim integrator `x_v` — the last two added in Deliverable 5) | Receives `P_load(t)` = facility profile + admitted job power; returns `V_pcc(t)`, `P_grid(t)`, internal states | Continuous states held by the ODE solver | Same process | **Built + simulated** (cycle-averaged model, not switching-level); NumPy/SciPy `solve_ivp` **reused** |
| SMIB grid model | Provide Thevenin source and line impedance behind the PCC | Part of the same ODE system | Continuous states (shared with converter model) | Same process | **Built + simulated** (equations for a hypothetical grid; parameters assumed) |
| ZIP baseline | Static constant-power reference on the same grid impedance; receives the **same `P_admitted(t)` trace** as the dynamic model so F3 compares models, not inputs | `P_admitted(t)`; returns its own `V_pcc(t)` | None | Same process | **Built + simulated** (analytic reference model) |
| Metrics module | Compute peak deviation, settling time, energy balance (C1), budget exceedance (MW·s), queue delay | Reads all time series and scheduler report | None | Same process | **Built** (real code) |
| Output store | Save time series (CSV), metrics and scheduler report (JSON) for inspection and tests | Files on disk | All run artifacts | Laptop filesystem | **Built** (real code) |

**What is simulated vs. real:** the grid (SMIB equivalent, not a real network), the converters (cycle-averaged, not switching-level), the message channel (delay/loss model, not a protocol), and the scheduler/operator (software modules, not real facilities). What is real: the Python code, the ODE solver, the file outputs.

**Consistency check:** every arrow in Figure 2 carries a named data item (`budget message`, `P_admitted(t)`, `P_load(t)`, `V_pcc(t)`); the only cross-part state that must survive between calls is the scheduler's latest accepted budget and the channel's pending queue — everything else is recomputed per run.

---

#### 5 Component design and interfaces

##### Component responsibility table

| Component | Responsibility | Key inputs | Key outputs | Requirement link |
| ------ | ------ | ------ | ------ | ------ |
| Scenario runner | Validate config, orchestrate run order, write artifacts | Config file (baseline MW, step MW/time, duration, delay/loss, seed) | Artifact files, run status | F1, Q1 |
| Load-step generator | Produce the deterministic facility load profile | Config | `P_load(t)` trace | F1 |
| Operator service | Decide whether to issue a budget and with what value | Issuance policy, current simulated time | Budget message or none | F4 |
| Budget channel | Hold messages for configured delay; drop per loss probability; preserve delivery order | Message, delay/loss config, RNG seed | Delivery event `{delivered_at, message}` or drop event | F4 |
| Workload scheduler | Admit queued jobs within the latest accepted budget; accumulate exceedance and queue delay | Job queue, delivered messages, current time | Admitted jobs, `P_admitted(t)`, exceedance MW·s, queue delay s | F4 |
| Converter+storage model | Integrate averaged state equations; report DC-bus and PCC quantities | `P_load(t)` (facility profile + admitted job power), parameters, initial state | `V_pcc(t)`, `P_grid(t)`, `V_dc(t)`, state trajectory, stability status | F2, C1 |
| SMIB grid model | Provide Thevenin voltage and line impedance inside the same ODE system | Parameters (E_g, R_g, L_g) | Shares states with converter model | F1, F2 |
| ZIP baseline | Produce the static constant-power reference response to the same step | Same step input, grid parameters | `V_pcc,zip(t)`, steady-state value | F1, F3 |
| Metrics module | Compute all reported quantities from traces and scheduler report | All time series, scheduler report, config | Metrics table (peak ΔV, settling time, energy imbalance, exceedance, delay) | F3, C1, F4, Q1 |
| Output store | Persist CSV time series and JSON metrics/report | All outputs | Files under `results/` | F1, Q1 |

##### Critical operation contract — linked to F4

**Operation:** `deliver_budget_and_admit` — one budget message traverses the channel and the scheduler decides admissions for the jobs waiting at that simulated time.

| Contract element | Specification |
| ------ | ------ |
| **Input** | Message `M = {budget_mw: float, sequence_number: int, timestamp: float}`; channel config `{delay_s: float ≥ 0, loss_probability: float ∈ [0,1]}`; scheduler state `{job_queue, latest_accepted: {seq, budget_mw} or none, current_time}`; RNG seed for reproducible loss decisions |
| **Output** | Delivery outcome `delivered_at` or `dropped`; scheduler result `{admitted_jobs: [...], rejected_or_queued_jobs: [...], budget_exceedance_MWs: float, queued_work_delay_s: float}`; status `ok` / `validation_error` / `no_budget` |
| **State changes** | Channel: message moves from pending queue to delivered/dropped. Scheduler: `latest_accepted` updates only if `sequence_number` is newer; admitted jobs leave the queue; exceedance and delay accumulators update |
| **Errors** | `budget_mw ≤ 0` or non-finite → reject message, `validation_error`, no state change. `sequence_number ≤ latest_accepted.seq` → duplicate/stale, ignored idempotently (no double-admission). Malformed message → dropped and logged. No message ever received → status `no_budget`; scheduler admits nothing (fail-safe) rather than guessing |
| **Success example** | Fresh message `{80 MW, seq 1, t=0}`, delay 0, loss 0. Scheduler accepts it; queued jobs totaling 75 MW are admitted; exceedance 0 MW·s; queue delay 0 s |
| **Unsuccessful example** | Same message with loss draw → dropped. Scheduler still holds stale budget `{100 MW, seq 0}` (or `no_budget` if none). It admits jobs up to the stale 100 MW; if actual grid limit is 80 MW, the run reports exceedance > 0 MW·s and nonzero queued delay — the failure is *reported*, not hidden |
| **Repeated calls** | Messages may arrive out of order or duplicated: only strictly newer `sequence_number` replaces `latest_accepted`; identical seq is ignored. The operation is idempotent per sequence number |
| **Authoritative state / restart** | The scheduler's `latest_accepted` and job queue are authoritative during a run; nothing persists across runs except saved artifacts (CSV/JSON). A restart re-runs from config — no recovery protocol needed |

**Interface details resolved in Deliverable 4 (Sections 6–7):**

* **Job model:** each queued job is `{job_id, arrival_time_s, power_mw, duration_s}`; jobs are non-preemptive — once admitted they run to completion, and admission stops when the sum of admitted power would exceed the latest accepted budget.
* **Exceedance reference:** budget exceedance (MW·s) is measured primarily against the **operator-side ground-truth budget** (what the grid can actually tolerate); exceedance versus the scheduler's *received* budget is also reported as a diagnostic showing the cost of staleness.
* **No-budget policy:** before the first valid message, the scheduler admits **nothing** and reports status `no_budget`; queued jobs accumulate delay. The scheduler never guesses a budget.
* **Reproducibility:** one seeded RNG per run drives all loss draws; the seed is recorded in run artifacts so every result can be replayed exactly.  

---

#### 6 Data structure design

Each record below represents one concept the algorithm must reason about — not just storage syntax. Example values come from the ordinary example in Section 2 (40 MW base, +20 MW step at t = 2 s, 80 MW budget, 10 s run).

##### Record table

| Record | Fields and example values | Relationships and rules | Persistence |
| ------ | ------ | ------ | ------ |
| `ScenarioConfig` | `baseline_mw: float = 40`, `step_mw: float = 20`, `step_time_s: float = 2.0`, `duration_s: float = 10.0`, `grid_r_ohm: float = 0.2`, `grid_l_h: float = 0.010`, `delay_s: float = 0.0`, `loss_probability: float = 0.0`, `rng_seed: int = 7` — extended in Deliverable 5 with `jobs`, `messages`, `ground_truth`, and battery/trim parameter blocks | One per run; validated before anything executes (all numeric fields finite; `step_time_s` inside `[0, duration_s]`; `loss_probability ∈ [0,1]`; powers > 0 where required) | Written into every output artifact's metadata (`config.json`) |
| `LoadStep` | derived profile: facility demand `P_load(t) = baseline + step(t) + admitted job power` — computed from config and scheduler state, not stored | The facility step is always delivered; only *job* power is admission-controlled (jobs draw only while `admitted`) | Recomputed per run; not persisted separately |
| `Job` | `job_id: str = "J03"`, `arrival_time_s: float = 0.5`, `power_mw: float = 15`, `duration_s: float = 3.0`, `status: enum {queued, admitted, done}` | `job_id` unique within a run; belongs to the scheduler's queue; `status` transitions queued → admitted → done, never backward | Lives in scheduler memory during a run |
| `BudgetMessage` | `budget_mw: float = 80`, `sequence_number: int = 3`, `timestamp: float = 4.2`, `message_id: str = "M-3"` | `sequence_number` strictly increasing per run; `message_id` unique; `budget_mw > 0` | Transient — exists only inside the channel/scheduler |
| `ChannelState` | `pending_queue: list[BudgetMessage]`, `config: {delay_s, loss_probability}`, `rng: Generator` | FIFO order of *delivered* messages preserved; a dropped message leaves only a log line | In-memory only; drop/deliver events written to the run report |
| `SchedulerState` | `job_queue: list[Job]`, `latest_accepted: {seq: int, budget_mw: float} \| none`, `exceedance_groundtruth_MWs: float`, `exceedance_received_MWs: float`, `queued_delay_s: float`, `status: enum {ok, no_budget}` | `latest_accepted` is authoritative for admission; only updated by a strictly newer `sequence_number`; all accumulators reset per run | In-memory during run; final values written to `scheduler_report.json` |
| `ConverterState` (continuous) | `i_g: float ≈ 5167 A`, `v_pcc: float ≈ 6943 V`, `i_c: float ≈ 5171 A`, `v_dc: float = 800 V`, `x_i: float = 0`, `e_batt: float` (SOC energy, bounded `[0, e_cap_j]` — 250 MJ initial in `case_s`), `x_v: float = 0` (DC-bus trim integrator, added Deliverable 5) | ODE states integrated by the solver; `v_dc > 0` and `0 ≤ e_batt ≤ e_cap` required by C1/plausibility; SOC gating tapers charge/discharge over `e_taper_j` | Solver-internal; final trajectory saved as CSV |
| `Metrics` | `peak_dev_V: float`, `settling_time_s: float`, `energy_imbalance: float`, `exceedance_MWs: float`, `queue_delay_s: float`, `status: enum {ok, UNSTABLE/NONPHYSICAL, SOLVER FAILED, validation_error}`, `energy_check: enum {passed, FAILED, not_evaluated}` | Computed once per run from saved traces; `status` reflects physical plausibility, not just solver success; `energy_check` reports the C1 result separately (implemented form — see Section 2) | `results/<run_id>/metrics.json` |
| `RunArtifacts` | `timeseries.csv` (columns `t, v_pcc, p_grid, v_dc, p_admitted_mw, e_batt, p_batt_w, p_load_w`), `metrics.json`, `scheduler_report.json`, `config.json`, `run_log.txt` | All files share one `run_id`; CSV rows aligned on the same time grid | Persisted per run under `results/`; retained for the whole experiment |

##### Ownership

| Fact | Authoritative owner | Why |
| ------ | ------ | ------ |
| Latest accepted budget `{seq, budget_mw}` | Workload scheduler | Only the scheduler decides admission; the channel does not interpret messages |
| Issued sequence numbers | Operator service | Monotonic issuance is the operator's responsibility; the scheduler only compares |
| Pending undelivered messages | Budget channel | The channel owns delay/loss timing; nobody else sees queued messages |
| Job admission state | Workload scheduler | Single writer — no other component mutates `Job.status` |
| Simulation results | Output store (files) | Derived once from traces; nothing recomputes or edits them |

##### Rules the data must obey

* `sequence_number` is unique and increasing per run; a duplicate or older value is ignored idempotently (Section 5 contract).
* At most one `latest_accepted` exists; it only moves forward in `seq`.
* `Job.status` never returns to `queued` after `admitted` (non-preemptive).
* `v_dc(t) > 0` and `e_batt ∈ [0, e_cap]` for a run to report `ok` — violation → `UNSTABLE/NONPHYSICAL` (observed in the spike's case U).
* `energy_imbalance < 0.01` for C1; otherwise the run is flagged, not silently passed.

##### Invalid combinations and prevention

| Invalid combination | Prevention / detection |
| ------ | ------ |
| `budget_mw ≤ 0`, non-finite config values, `step_time_s` outside the run | `ScenarioConfig` validation before any simulation; `validation_error`, no artifacts |
| Two messages with the same `sequence_number` but different budgets | Scheduler keeps the first accepted; duplicate flagged in run log |
| Job power sum exceeding budget at admission time | Admission loop checks cumulative power before each admit (Section 7) |
| `e_batt` driven below 0 or above `e_cap` by the battery controller | SOC gating in the model (implemented Deliverable 5, tapered over `e_taper_j`); plausibility check flags violation |

##### Retention and deletion

Everything needed to reproduce or audit a result lives in `results/<run_id>/` and is retained for the entire experiment — small files (one 10 s run ≈ tens of KB CSV). Nothing persists between runs except artifacts; deleting a run directory removes that run's evidence only. There is no database and no recovery protocol — a "restart" is simply re-running from `config.json` with the same `rng_seed`.

##### Example record (illustrative)

```json
{
  "run_id": "run-001",
  "config": {"baseline_mw": 40, "step_mw": 20, "step_time_s": 2.0,
             "duration_s": 10.0, "delay_s": 0.5, "loss_probability": 0.0,
             "rng_seed": 7},
  "budget_messages": [
    {"message_id": "M-1", "budget_mw": 80, "sequence_number": 1,
     "timestamp": 0.0, "delivered_at": 0.5}
  ],
  "scheduler": {"latest_accepted": {"seq": 1, "budget_mw": 80},
                "exceedance_groundtruth_MWs": 12.4,
                "queued_delay_s": 1.8, "status": "ok"}
}
```

---

#### 7 Algorithm design and execution

##### Critical algorithm — `deliver_budget_and_admit` (linked to F4)

The name hides one guarantee worth exposing: **admission decisions and the message-acceptance decision are each atomic with respect to scheduler state** — in this single-process prototype they execute inside one event-loop step, so no other event can interleave between "check budget" and "update state." That is the bounded form of the RoomReserve "protected decision": the check-and-set is indivisible *within the simulation's event ordering*.

```text
RUN_SCENARIO(config)
    validate config; on failure return validation_error (no artifacts)
    rng = seeded generator(config.rng_seed)
    state = fresh SchedulerState, ChannelState, ConverterState
    schedule operator issuance events and job arrivals from config
    t = 0
    while t <= config.duration_s:
        advance to next event time (message delivery/due, job arrival,
                                     budget issuance, solver output grid)
        deliver_due_messages(channel, state)      # applies delay/loss once
        admit_queued_jobs(scheduler, state, t)    # Section 5 contract
        step electrical ODE over the interval     # converter + grid + ZIP
    compute metrics from saved traces (peak dev, settling, energy, exceedance)
    write artifacts; return run status

DELIVER_DUE_MESSAGES(channel, scheduler)
    for each message whose deliver_at <= now, in FIFO order:
        if rng.draw() < channel.loss_probability:
            log "dropped"; remove from pending; continue
        if message.sequence_number <= scheduler.latest_accepted.seq:
            log "stale/duplicate ignored"; remove; continue
        scheduler.latest_accepted = {seq, budget_mw}
        remove from pending; log "accepted"

ADMIT_QUEUED_JOBS(scheduler, now)
    if scheduler.latest_accepted is none:
        scheduler.status = "no_budget"; return       # fail-safe
    admitted_power = sum(power of running jobs)
    for job in scheduler.job_queue (arrival order):
        if admitted_power + job.power_mw <= latest_accepted.budget_mw:
            job.status = admitted; admitted_power += job.power_mw
            record admission time
        else:
            leave queued; accumulate prospective queue delay
    update exceedance_MWs against ground-truth and received budgets
    update queued_delay_s for jobs still waiting
```

##### Normal sequence (fresh message, ordinary example)

1. `RUN_SCENARIO` validates config `{40 MW base, +20 MW step at 2 s, 80 MW budget, delay 0, loss 0}`.
2. At `t = 0` the operator issues `M-1 {budget 80 MW, seq 1}`; the channel delivers it immediately.
3. `DELIVER_DUE_MESSAGES` accepts it: `latest_accepted = {seq 1, 80 MW}`.
4. Jobs `J01` (30 MW) and `J03` (15 MW) arrive; cumulative 45 MW ≤ 80 MW → both admitted; `P_admitted(t)` steps up. *(Illustrative job set — `case_s` runs with an empty job queue; the T3 workload in Section 10 is what exercises admission.)*
5. The ODE integrates `P_load(t)` = facility profile + admitted job power; traces saved.
6. Metrics computed; artifacts written; status `ok`.

##### Operation flow — `deliver_budget_and_admit` (linked to F4)

![Flowchart of the budget-delivery operation: the operator issues a message; the channel applies delay and a loss draw; a dropped message means no delivery; a delivered message is ignored if its sequence number is stale, otherwise accepted as the latest budget; the scheduler then admits queued jobs up to the current budget and accumulates exceedance and queue delay into the scheduler report](images/budget_flow.svg)

*Figure 3. Operation flow for `deliver_budget_and_admit`, rendered from `evidence/budget_flow.mmd`. Read left to right: the only way the scheduler's budget improves is a delivered message with a newer `sequence_number`; every other path — dropped, stale, duplicate — leaves it on the previous budget, and exceedance versus the ground-truth budget plus queue delay are accumulated either way and reported.*

##### Interrupted sequence — message dropped mid-run

1. Same setup but message `M-2 {budget 60 MW, seq 2, t = 2 s}` is dropped (per-message `force_drop`, equivalent to a failing loss draw — used so `M-1` still delivers).
2. At `t = 2 s` the channel drops `M-2`; the scheduler still holds `{seq 1, 100 MW}`.
3. `ADMIT_QUEUED_JOBS` keeps admitting under the stale 100 MW budget; since the ground-truth limit drops to 60 MW at t = 2 s, `exceedance_groundtruth_MWs` grows while `exceedance_received_MWs` stays low — the *difference* is the measured cost of the lost message.
4. The run completes and reports both exceedances plus queue delay — the failure is observable in the output, not hidden.
5. Surviving state: all previously admitted jobs and the stale `latest_accepted`; recovery is simply the next successfully delivered message with a newer `seq`.

##### Overlapping activity — duplicate and out-of-order messages

If `M-2` is delayed and `M-3` arrives first (or `M-2` is retr duplicated), the `sequence_number` check ensures only the newest accepted budget governs: an older `seq` arriving later is ignored idempotently — no double-admission, no regression to a stale budget. Because admission and acceptance each complete within one event-loop step, two events at the same timestamp are processed in deterministic config order; there is no read-then-write window inside the scheduler.

##### How the correctness rule (C1) is protected under overlap

C1 is an *energy bookkeeping* invariant, not a concurrency rule: the implemented check `E_in ≈ E_load − E_batt + E_loss` is computed **after** the run by integrating the saved traces (Section 2 gives the signed-term definition and the PCC boundary note). Event ordering cannot corrupt it because the integrals use final recorded power series, not intermediate scheduler state. The battery's contribution is the signed integral of `P_batt` — which is why the SOC state (`e_batt`, added in Deliverable 5) is required for the check to be physically meaningful.

##### Resource estimate

The spike needed ~13k solver evaluations for a 10 s run (≈1–2 s wall clock observed). The event side is trivial: ≤ a few hundred messages/jobs per run, each O(queue length). No indexing is needed at this scale; a scan of the job queue per admission event is sufficient. If Semester II scales to thousands of jobs, a priority queue keyed by arrival time would be the upgrade — noted, not built.

---

#### 8 Failures and security

##### Adverse scenarios (what may already have happened → intended behavior → check and observed result)

| # | Scenario | State that may survive | Expected behavior | Check and observed result |
| ------ | ------ | ------ | ------ | ------ |
| A1 | Budget message delayed or dropped mid-run | Previously admitted jobs; scheduler's stale `latest_accepted`; channel's pending queue | Scheduler keeps operating under the last accepted budget, never guesses; exceedance vs. ground truth and queue delay accumulate and are reported in `scheduler_report.json`; next newer `seq` restores correct behavior | Test T3: run identical workload with fresh vs. delayed vs. dropped message; verify exceedance/delay ordering appears in the report — **observed**: 0 < 40 < 45 MW·s exceedance, 4.0 > 1.0 > 0 job·s delay |
| A2 | ODE produces nonphysical states (case U demonstrated: `v_dc → −607 kV` in the spike; `v_dc → −152 kV…+157 kV` in the full pipeline) | Partial time series up to the failure point | Plausibility check marks run `UNSTABLE/NONPHYSICAL`; no settled result is reported; artifacts still saved for diagnosis | Test T4: run case U parameters; assert status is `UNSTABLE`, not `ok` — **observed** |
| A3 | Energy imbalance exceeds the C1 bound (spike measured 14.9%) | Complete traces and metrics | Run is flagged `energy_check_failed`; the imbalance value is reported, not hidden; no claim of C1 satisfaction | Test T2: compute imbalance on case S; assert < 0.01 — **observed passing at ≈0** after the bookkeeping and DC-bus-trim fixes (see Section 10 for the corrected root cause) |
| A4 | Invalid configuration (negative step, `budget_mw ≤ 0`, `loss_probability > 1`, `step_time_s` outside run) | Nothing — validation precedes all state changes | `validation_error` returned; zero output files written | Test T5: feed malformed configs; assert rejection and empty `results/` — **observed** on three configs |

##### Selected adverse case for the prototype

**A1 — the dropped/delayed budget message.** It is the project's distributed-systems core: it is the only scenario where two independent participants act on different information, it directly exercises the F4 contract and the open research question, and the spike already proved the electrical side can host it. Demonstrating it shows the tool reports coordination failures honestly rather than smoothing them over.

##### Excluded conditions and consequences

* Real network behavior (TCP retries, authentication, adversarial injection) — the channel is a delay/loss model; consequences of real protocol semantics are future integration work (no Semester II milestone covers them).
* Operator reactivity — the operator service follows a fixed issuance schedule from config; it does not observe simulated grid state and decide dynamically. A feedback-driven operator is Semester II work; the scripted version still creates the stale-information condition under study.
* Switching-level converter behavior and harmonics — the averaged model cannot show them; conclusions are bounded to the control bandwidth.
* Permanent artifact loss or disk failure — artifacts are files; a lost `results/` directory means re-running from `config.json` + `rng_seed`.
* Multi-run statistical claims — a handful of seeded runs supports "observed under these conditions," not probabilistic guarantees.

##### Plausible misuse cases

| Possible misuse and affected asset | Response | Remaining limitation and check |
| ------ | ------ | ------ |
| M1: Config with absurd-but-valid values (e.g., `loss_probability = 1.0`, `delay_s = 100`, `step_mw = 500`) | Validation accepts them (they are legal); the run executes and reports `no_budget`/extreme metrics honestly — the tool does not crash or fabricate | Cannot detect *physically implausible* parameters; mitigation is documenting that all parameters are assumptions pending source justification |
| M2: Reusing `rng_seed` across fresh/delayed/lost comparisons, or hand-editing `scheduler_report.json` | Same seed → identical loss draws → comparisons are controlled and replayable (a feature); artifacts are regenerated each run, so edits are overwritten — integrity relies on regenerating, not tamper-proofing | A determined editor could fake artifacts; accepted limitation for an academic prototype — reproducibility via `config.json` + seed is the check |

##### Failure model summary

The design handles: stale/duplicate/missing messages, solver divergence (reported, not masked), energy-check violations (flagged), and invalid configs (rejected pre-state). It does not handle: real protocol attacks, storage loss, or physically impossible parameters — each stated above with its consequence.  

---

#### 9 Implementation and feasibility

##### Minimal implementation path

All five steps below are now implemented (Deliverable 5) — see "Working path" and "Recorded results" in this section for observed outcomes. The original ordering, each step tied to a requirement and independently checkable:

1. **Step-response spike (done, see below):** reduced converter+storage + SMIB grid model under one 20 MW step → evidence for F2 stability and the dynamic-vs-ZIP comparison seed for F3.
2. **ZIP baseline + metrics table:** same step through the static model; report peak ΔV and settling time for both → F1, F3.
3. **Reference-case verification:** confirm case S settles within the pre-stated band and case U is flagged unstable/nonphysical; fix the C1 energy imbalance (14.9% in the spike, target <1% — **resolved in Deliverable 5**, root cause was bookkeeping + missing DC-bus regulation, see Section 10 T2) by completing loss terms and adding battery SOC → F2, C1.
4. **Budget channel + scheduler:** implement `deliver_budget_and_admit` (Section 5) with fresh/delayed/lost conditions → F4.
5. **Benchmark + packaging:** time the full 10 s scenario against Q1's proposed 5 s target; write run instructions → Q1.

**Refined after the spike (Deliverable 4):** step 3 now has concrete subtasks — add the `e_batt` SOC state with `[0, e_cap]` gating (done; the recharge path was deferred to Semester II milestone 1 — see Section 11), complete the C1 loss terms (done — imbalance ≈0), and port the plausibility-bounds status check into the main runner (done). Step 4 uses the Section 6 records and Section 7 pseudocode verbatim. The spike script (`evidence/feasibility_step.py`) remains the reference implementation for the electrical half.

##### Feasibility experiment — question, procedure, evidence, finding, decision

**Question (high-impact uncertainty):** does the single averaged converter-plus-storage model produce a stable, bounded PCC-voltage response under the configured 20 MW step without numerical stiffness — and does an undersized-storage variant fail loudly rather than report a false settled result?

**Procedure:** `evidence/feasibility_step.py` integrates the averaged model (grid Thevenin + input capacitor + lagged converter + DC bus + battery droop/integral controller) with SciPy `solve_ivp` (LSODA) over a 10 s run, step at t = 2 s. Case S: 30 MW battery rating. Case U: 15 MW rating (below the 20 MW step). A static ZIP steady-state solve provides the baseline. Recorded November 20, 2026 on Python 3.14.0, NumPy 2.4.4, SciPy 1.17.1. All parameters are assumed placeholders.

**Evidence (actual recorded output):**

```
S nominal (30 MW battery): status ok; v_pcc 6942.6 -> 6939.7 V;
  peak deviation vs pre-step 3.02 V; v_dc min 759.8 V; nfev 12910;
  battery energy delivered 211.9 MJ; energy imbalance 0.149
U undersized (15 MW):      status UNSTABLE/NONPHYSICAL;
  v_dc_min -606,700 V; v_pcc_post 6559.5 V; nfev 12908
ZIP baseline (60 MW):      v_pcc steady-state 5960.9 V
dynamic-vs-ZIP delta:      978.8 V
```

**Findings:**

1. The averaged model is numerically stable and fast for case S (12,910 solver evaluations, bounded states) — the stiffness concern is manageable at these parameters.
2. Case U is correctly flagged `UNSTABLE/NONPHYSICAL` by the added plausibility check (v_dc → −607 kV) instead of returning a settled-looking trace — the "report, don't mask" requirement works.
3. The dynamic model's post-step PCC voltage (6939.7 V) differs from the ZIP baseline (5960.9 V) by ~979 V — a measurable modeling gap, supporting the project's premise. **Caveat:** part of this gap is an artifact — the spike's battery supplies 211.9 MJ with no recharge, so it buffers more than a real battery could; with SOC limits the gap will narrow. Quantifying the honest gap is Deliverable 4 work.
4. Two defects found: (a) energy imbalance 14.9% exceeds the C1 target of 1% — loss terms are incomplete and battery energy needs signed SOC accounting; (b) the battery is the only DC-bus regulating element, so it supplies net energy indefinitely — a recharge/SOC loop is required.
5. Case S's peak PCC deviation is only 3 V because the 30 MW battery absorbs nearly the whole step — visible transient deviation will need weaker storage or a faster metric window; noted for parameter selection.

**Resulting design decisions:** keep the averaged model (Decision 1 confirmed with conditions); add a battery state-of-charge state with charge/discharge limits and a recharge path; complete the C1 loss accounting; adopt the plausibility-bounds check as a standard output status for all runs; treat all spike numbers as measurements of *this script only*, not of the final simulator.

##### Working path — what was built (Deliverable 5)

The end-to-end path now exists as the `simulator/` package: `python -m simulator run configs/case_s.json` validates a `ScenarioConfig`, schedules message-delivery/job-arrival/completion/step events on a deterministic priority queue, delivers budget messages through the delay/loss channel (seeded RNG), admits non-preemptive jobs against `latest_accepted`, integrates the 7-state averaged ODE interval-by-interval with SciPy LSODA, computes the ZIP baseline on the same admitted-power trace, evaluates metrics including the C1 energy check, and writes `results/<run_id>/{config.json, timeseries.csv, metrics.json, scheduler_report.json, run_log.txt}`. Reused: NumPy/SciPy. Simulated: grid, converters, channel, operator, scheduler. Incomplete: recharge control, parameter justification. Blocked: none.

**Reconciliation note (Sections 4–8 vs. build):** two design details changed during implementation and are recorded here rather than silently diverging. (a) `P_load(t)` is `baseline + step + admitted job power` — "capped by admitted power" is enforced by the scheduler only letting admitted jobs draw; there is no separate post-hoc cap. (b) The electrical model gained two states beyond Section 5's list: `e_batt` (SOC, bounded `[0, e_cap_j]` with a tapered gate over `e_taper_j`) and `x_v` (a proportional-integral trim on the converter current reference regulating `v_dc`). The trim was necessary because the spike's battery was the *only* DC-bus regulating element; once SOC bounds stopped it from acting as an infinite source, `v_dc` diverged within ~3 s. With the trim, the converter holds the bus and the battery becomes an assist device — matching how real DC links are controlled. SimPy was not used: the event set is small and deterministic ordering is required, so a hand-rolled priority queue replaced it (noted in Section 12). (c) F3 is satisfied in its steady-state form: the ZIP baseline is algebraic (no dynamics), so the implemented comparison reports post-step `v_pcc` for both models plus `dynamic_vs_zip_delta_V` rather than transient peak/settling times for both — peak deviation and settling are reported for the dynamic model only.

##### Recorded results — normal and adverse tests (observed, not targets)

Environment: Windows laptop, Python 3.14.0, NumPy 2.4.4, SciPy 1.17.1; `requirements.txt` pins the scientific stack; every `config.json` artifact records versions and `rng_seed`. Full evidence: `results/case-s`, `results/case-u`, `results/t3-{fresh,delayed,lost}`; runner `evidence/run_all.py` (also the CI job in `.github/workflows/ci.yml`).

| Run | Status | Key observations (from `metrics.json` / `scheduler_report.json`) |
| ------ | ------ | ------ |
| `case-s` (T1+T2) | `ok` | `v_pcc` 7974 → 6400.7 V post-step; peak deviation 548.5 V; `v_dc_min` 801.1 V; ZIP post-step 5960.9 V → dynamic-vs-ZIP delta **+439.8 V** (spike reported +978.8 V — the honest gap narrowed once the battery stopped being an infinite source, consistent with the Section 9 caveat); energy imbalance **0** → `energy_check: passed` |
| `case-u` (T4) | `UNSTABLE/NONPHYSICAL` | `v_dc` range [−152 kV, +157 kV] flagged; no settled metrics claimed — matches pre-registration |
| `t3-fresh` (T3a) | `ok` | exceedance vs ground truth **0.0 MW·s**; queue delay **4.0 job·s** (J2 waits ~2 s for J1, as pre-registered); `v_pcc_post` 6616 V |
| `t3-delayed` (T3b, M-2 +3 s) | `UNSTABLE/NONPHYSICAL` | exceedance **40.0 MW·s**; queue delay **1.0 job·s**; `v_dc` dipped to −4.7 kV during over-admission transients — the stale 100 MW budget let the scheduler admit 90 MW of jobs the grid could not host |
| `t3-lost` (T3c, M-2 dropped) | `UNSTABLE/NONPHYSICAL` | exceedance **45.0 MW·s**; queue delay **0.0 job·s**; same `v_dc` violation signature |
| `bad_budget`, `bad_loss`, `bad_step` (T5) | `validation_error` | rejected before any state change; `results/` gained zero files for each |

**T3 verdict:** the pre-registered ordering held exactly — `exceedance(fresh) < delayed < lost` (0 < 40 < 45 MW·s) and `queued_delay(fresh) > delayed > lost` (4.0 > 1.0 > 0 job·s). This answers the Section 2 open question affirmatively: a delayed or lost budget message measurably increases budget exceedance and, in this model, can drive the plant into a flagged-unstable state.

**T2 verdict — honest correction of the pre-registration:** the test was pre-registered as "expected to fail until SOC fixes land." It passes (imbalance ≈ 0 ≪ 0.01), but investigation showed the spike's 14.9% was *not* primarily a missing-SOC problem: (a) the spike's loss term included `R_G i_g²`, which is upstream of the PCC measurement point `v_pcc·i_g` and therefore double-counted (~15% of input — matching the observed imbalance almost exactly); and (b) the battery-as-sole-DC-regulator structure diverged once SOC was bounded. Fixing the bookkeeping and adding the `x_v` trim resolved both. SOC gating is still required — without it the battery supplies unbounded net energy (the spike delivered 211.9 MJ in 10 s) — but the C1 failure had a bookkeeping root cause the pre-registration did not anticipate. This is recorded as a real finding, not a retcon: the pre-registered expectation and its revision are both in Section 10.

##### Benchmark measurement (Q1)

| Quantity | Value | Notes |
| ------ | ------ | ------ |
| Wall time, `case-s` 10 s run | 0.8–1.2 s across recorded runs | includes Python startup, ODE, metrics, artifact writes |
| Solver evaluations (`nfev`) | ~13.7k (`case-s`), ~14.4–14.8k (T3 runs) | vs. spike's 12.9k — event-loop overhead is small |
| Proposed target | < 5 s wall per 10 s scenario | **met** (~4× margin) |
| Baseline reference | spike `evidence/feasibility_step.py`: 12,910 `nfev` for one 10 s electrical solve | the full pipeline costs ≈6% more solver work than the electrical half alone |
| Limits | single deterministic step, one parameter set, laptop CPU; no averaging across seeds beyond `rng_seed=7` runs | unsuitable for statistical claims; unsuccessful runs (case U, T3 delayed/lost) are included above, not discarded |

##### Current implementation status

The full working path is implemented and exercised (`simulator/`, `configs/`, `evidence/run_all.py`, `.github/workflows/ci.yml`). Remaining incomplete parts: battery recharge logic (battery is sized per scenario to outlast the run — depletion collapses the DC bus, a documented limitation), parameter sourcing (all values remain assumed placeholders), and CI is green on the hosted GitHub Actions runner (run #1, 2026-12-06) plus a recorded local CI-equivalent run.

##### Run instructions and continuous integration

From the project root with `pip install -r requirements.txt`:

```bash
python -m simulator run configs/case_s.json   # normal step -> results/case-s/
python -m simulator run configs/case_u.json   # adverse case -> UNSTABLE
python evidence/run_t3.py                   # fresh/delayed/lost T3 set
python evidence/run_all.py                  # full evidence set (CI entry point)
```

Diagnosis: `run_log.txt` lists issued/dropped/accepted/ignored messages; `metrics.json` carries `status` and `status_detail`; `scheduler_report.json` carries admission times, exceedance, and queue delay; `timeseries.csv` is the trajectory. A "restart" is re-running from `config.json` + `rng_seed`. CI: `.github/workflows/ci.yml` runs `evidence/run_all.py` on push/PR and asserts the artifact files exist. **Hosted CI recorded:** GitHub Actions run #1 passed (green) on the first push, 2026-12-06 — ubuntu-latest, Python 3.12; a manual `run_all.py` in a Linux codespace produced metrics identical to the Windows artifacts (same `v_pcc_post` values), confirming `rng_seed` reproducibility across OS. The CI-equivalent check was also executed locally on 2026-12-06 — full JSON output recorded in `evidence/ci_check_2026-12-06.txt` (all five runs plus the three rejections, exit codes and stdout/stderr preserved). Code revision for all Deliverable-5 evidence: `simulator/__init__.py` `__version__ = "0.1.0"`, embedded in every artifact's `config.json` alongside Python/NumPy/SciPy versions and `rng_seed`.  

---

#### 10 Testing and verification

All tests link requirement IDs to expected results written **before** running. Status words follow the guide: planned / implemented / observed / blocked / deferred. Tests run against `evidence/` scripts; results land in `results/<run_id>/`.

##### Test specifications (expected results pre-registered before running; statuses observed in Deliverable 5)

| Test | Requirement | Setup | Procedure | Expected result (pre-registered) | Status |
| ------ | ------ | ------ | ------ | ------ | ------ |
| **T1 — normal step response** | F1, F2 | Case S config: 40 MW base, +20 MW step at 2 s, 10 s, nominal grid/converter params, fresh 80 MW budget | Run end-to-end; inspect `timeseries.csv` and `metrics.json` | Status `ok`; complete aligned `v_pcc(t)`/`p_grid(t)` for dynamic and ZIP models; `v_dc(t) > 0` throughout; peak deviation and settling time reported for both models | **Observed — met.** `results/case-s`: status `ok`, `v_dc_min` 801.1 V, peak deviation 548.5 V, dynamic-vs-ZIP delta +439.8 V (code revision: `simulator 0.1.0`, recorded in `results/case-s/config.json`; figure: `evidence/figures/case_s_timeseries.png`, generated by `evidence/plot_results.py`) |
| **T2 — energy balance (C1)** | C1 | Same case S run | Integrate `p_in`, `p_load`, battery `ΔE`, and loss terms from saved traces; compute relative imbalance | `|imbalance| < 0.01` and `v_dc > 0` ∀t. **Honest note:** the spike measured 0.149 — this test is expected to FAIL until battery SOC and loss terms are completed in Deliverable 5; a failure here is a real finding, not a test bug | **Observed — met, with corrected root cause.** `energy_imbalance` ≈ 0 on `case-s`. The pre-registered "expected fail" was wrong about the cause: the 14.9% was dominated by a double-counted `R_G i_g²` loss term (upstream of the PCC measurement point) plus the missing DC-bus trim, not by missing SOC alone. Both the original expectation and this revision are preserved here and in Section 9 |
| **T3 — budget message conditions (F4)** — *selected adverse demonstration (A1)* | F4 | Job workload (fixed across runs): `J1` 40 MW/4 s at t=0.5, `J2` 30 MW/4 s at t=2.5, `J3` 20 MW/4 s at t=3.5, `J4` 15 MW/3 s at t=5.5. Operator sends `M1` {budget 100 MW, seq 1} at t=0 and `M2` {budget 60 MW, seq 2} at t=2.0; ground-truth grid limit is 60 MW from t=2.0. Jobs are non-preemptive, so the interesting window is admissions *after* t=2.0. Three runs, same `rng_seed`: (a) `M2` fresh (delay 0), (b) `M2` delayed 3 s, (c) `M2` dropped (loss draw fails). | Run each condition; compare `scheduler_report.json` | Ordering must hold: `exceedance_groundtruth_MWs(fresh) < (delayed) < (lost)` while `queued_delay_s(fresh) > (delayed) > (lost)` — stricter effective budget means more queueing, looser means more exceedance; in the fresh run `J2` queues ~2 s then admits; duplicate/older `seq` produces no double-admission or regression to a stale budget | **Observed — met.** `results/t3-{fresh,delayed,lost}` via `evidence/run_t3.py`: exceedance 0.0 < 40.0 < 45.0 MW·s and queue delay 4.0 > 1.0 > 0.0 job·s, exactly the pre-registered ordering; fresh run `ok`, delayed/lost `UNSTABLE/NONPHYSICAL` (`v_dc` ≈ −4.7 kV transients during over-admission). Saved state: full traces + reports under `results/t3-{fresh,delayed,lost}/`; caller-visible outcome for the dropped-message case (`t3-lost`): `metrics.json` status `UNSTABLE/NONPHYSICAL` plus `scheduler_report.json` showing exceedance 45.0 MW·s vs. ground truth and 0.0 job·s queue delay — the coordination failure is reported, not hidden. Code revision: `simulator 0.1.0` (see `config.json` artifacts). Note: T3 uses a reduced facility profile (10+10 MW) so the fresh run stays inside the grid's deliverable region — documented assumption. Figure: `evidence/figures/t3_message_conditions.png` |
| **T4 — case U instability reporting** | F2 | Case U config: battery rating below step size | Run; inspect status field | Status `UNSTABLE/NONPHYSICAL` (or solver failure surfaced); **no** settled metrics reported. Spike observed this behavior — `v_dc → −607 kV` correctly flagged | **Observed — met.** `results/case-u`: `UNSTABLE/NONPHYSICAL`, `v_dc` range [−152 kV, +157 kV] flagged; energy check `not_evaluated`; figure: `evidence/figures/case_u_unstable.png` |
| **T5 — invalid config rejection** | F1 | Configs with `budget_mw = 0`, negative `step_mw`, `loss_probability = 1.5`, `step_time_s > duration_s` | Attempt each run | `validation_error`; zero files in `results/` for that run | **Observed — met.** `configs/bad_{budget,loss,step}.json` each returned `validation_error` (exit 2) with zero artifacts written |

##### Result figures

The selected adverse demonstration (T3) is summarized below; left panel shows `v_pcc(t)` for the three message conditions (fresh settles, delayed and lost collapse), center and right panels show the pre-registered exceedance and queue-delay orderings. Generated by `evidence/plot_results.py` from `results/t3-*/`; companion figures `case_s_timeseries.png` (T1) and `case_u_unstable.png` (T4) live in the same directory.

![T3 budget-message conditions: v_pcc traces for fresh/delayed/lost runs plus exceedance and queue-delay bars](evidence/figures/t3_message_conditions.png)

##### Baseline and measurement method

* **Electrical baseline:** the static ZIP model on identical inputs — the incumbent practice the project measures itself against (F3). Comparison metric: peak `v_pcc` deviation and settling time, dynamic minus ZIP.
* **Coordination baseline:** the fresh-message run is the control; delayed and lost runs are the treatments. Metrics: `exceedance_groundtruth_MWs`, `exceedance_received_MWs`, `queued_delay_s`.
* **Performance (Q1) — measured:** wall-clock 0.8–1.2 s per 10 s scenario (~13.7k solver evaluations) on the development laptop, Python 3.14.0 / NumPy 2.4.4 / SciPy 1.17.1 — inside the proposed < 5 s target with ~4× margin. Recorded per-run in `metrics.json` (`wall_time_s`, `nfev`); unsuccessful runs (case U, T3 delayed/lost) are reported alongside, not discarded.
* **Benchmark honesty:** numbers are reported per run with `run_id`, seed, and environment; no averaging hides variance; failed runs count in the report, not discarded.  

---

#### 11 Operation maintenance and future work

##### Main risks and maintenance considerations

| Risk / maintenance item | Why it matters | Mitigation / plan |
| ------ | ------ | ------ |
| Battery sized per scenario; no recharge logic — depletion mid-run collapses the DC bus | Undermines long-run validity and the dynamic-vs-ZIP comparison at longer horizons | `e_batt` state + tapered SOC gate now bound energy (C1 passes); recharge/energy-management is the top Semester II item; every artifact records `e_batt(t)` so depletion is visible, not hidden |
| All electrical parameters are assumed placeholders (incl. new trim gains `kv_p`, `kv_i`, `i_trim_max_a`, untuned) | Conclusions could be parameter-sensitive; the trim gains were chosen for stability, not optimality | Cite Middlebrook/Åström-Murray values where possible; sweep key parameters; label every result with its parameter set |
| Averaged model cannot show switching harmonics | Grid-facing conclusions bounded to control bandwidth | Documented limitation; EMT validation identified as future integration work, not a Semester II milestone |
| Message channel is delay/loss only — no retries, auth, real protocol | Real deployments have richer failure modes | Explicitly scoped; revisit if reviewers require idempotency (Decision 2 revisit condition) |
| Solver stiffness under aggressive parameters or DC-bus energy depletion | Could stall or diverge — observed twice: case U (rating) and T3 delayed/lost (over-admission transients drove `v_dc` to −4.7 kV) | Plausibility status check flags all observed cases; `max_step` bounded; Radou/BDF fallback remains a Semester II option |
| Reproducibility drift (dependency versions, seeds) | Results must be replayable | `requirements.txt` pinned; `rng_seed`, Python/NumPy/SciPy versions recorded in every `config.json` artifact; CI workflow added — hosted GitHub Actions run #1 green on first push (2026-12-06); Linux codespace re-run reproduced identical metrics |

##### Startup and diagnosis

Setup: `pip install -r requirements.txt` (Python 3.x; developed on 3.14.0). Run one scenario: `python -m simulator run configs/case_s.json` → artifacts in `results/case-s/`. Run the full evidence set: `python evidence/run_all.py` (CI entry point; `.github/workflows/ci.yml` runs it on push/PR). The spike remains available at `python evidence/feasibility_step.py`.

Diagnosis: `run_log.txt` lists issued/dropped/accepted/ignored budget messages; `metrics.json` carries `status` (`ok` / `UNSTABLE/NONPHYSICAL` / `validation_error`) and `status_detail`; `scheduler_report.json` carries per-job admission times, exceedance vs. ground truth and received budget, and queue delay; `timeseries.csv` holds the aligned trajectory (`t, v_pcc, p_grid, v_dc, p_admitted_mw, e_batt, p_batt_w, p_load_w`).

Recovery: no persistent state — re-run from `config.json` + `rng_seed` reproduces a run exactly. `UNSTABLE` runs are diagnosed by inspecting parameters (over-admission, undersized battery, or depletion), not retried blindly. Artifacts are only written after metrics succeed; a `validation_error` writes nothing. A future change lands as a new `run_id` directory — old evidence is never overwritten, giving rollback by pointing tests at a prior `run_id`.

##### Likely future change: battery recharge / energy management

The most probable next change is adding a recharge path so the battery is not sized per scenario. Today `e_batt` only discharges; a long run or larger step depletes it and the DC bus collapses (observed signature: `v_dc` → large negative, status `UNSTABLE/NONPHYSICAL`). The charge path already exists physically — `p_batt < 0` charges — so the change is a *schedule/policy*, not new physics. Rollback is a config flag: `recharge_enabled: false` reproduces today's behavior exactly, and old `results/` directories remain valid evidence.

| Element | Current state | After recharge change |
| ------ | ------ | ------ |
| **Components** | `electrical.py` battery controller (droop + `x_v` trim); scheduler unaffected | `electrical.py` gains a recharge mode (e.g., recharge when `e_batt < e_low` and grid headroom exists); `metrics.py` reports net energy throughput |
| **Interfaces** | `ScenarioConfig` has `e_batt0_j`, `e_cap_j`, `e_taper_j`, power ratings; no recharge fields | `ScenarioConfig` adds `recharge_enabled`, `e_low_j`, `recharge_power_w`; `metrics.json` adds `e_batt_net_J`; `scheduler_report.json` unchanged |
| **Data** | `e_batt(t)` already recorded in `timeseries.csv`; SOC bounds `[0, e_cap]` enforced | Same columns; `e_batt` now cycles instead of monotone-depleting; C1 formula unchanged (signed `P_batt` integral already handles charge) |
| **Tests** | T1–T5 pass on 10 s runs where depletion never binds | New T6: extended-duration run (e.g., 60 s) asserting `e_batt` stays in bounds and `v_dc > 0` throughout; T2 energy check must still pass — recharge energy appears in `E_in`, which the PCC boundary already accounts for |

##### Semester II milestones

| # | Milestone | Depends on | Completion criteria |
| --- | ------ | ------ | ------ |
| 1 | Battery recharge + energy management | Working path (done); `e_batt`/`x_v` states (done) | T6 passes: `e_batt` bounded over ≥60 s runs, `v_dc > 0` throughout, C1 imbalance < 0.01 with recharge active; dynamic-vs-ZIP gap re-measured at longer horizons |
| 2 | Parameter sourcing + sensitivity sweep | Milestone 1 (runs must be physically sustainable first) | Each electrical parameter traced to a citation or explicitly labeled assumed; sweep of ≥3 values for step size, grid impedance, battery rating; results report sensitivity, not single points |
| 3 | Simple stochastic workload (shrunk scope) | Milestone 2 parameter set | Config accepts a two-mode workload (e.g., Poisson job arrivals or an on/off burst pattern — not a full distribution framework); ≥10 seeded runs report exceedance/queue-delay mean and spread, replacing single-run claims |
| 4 | Impedance-ratio analysis (`Z_in(f)`) | Milestone 2 | Bode-style magnitude/phase comparison of source vs. load impedance per Middlebrook [1]; connects the averaged model's input impedance to `images/impedance_resonance.svg`; delivers the independent stability check Section 2 pre-registered for cases S/U |
| 5 | Adaptive scheduling (multi-bus → future integration) | Milestone 1 | Operator service reacts to simulated grid state (e.g., `v_pcc` or measured exceedance) instead of a fixed issuance schedule — closes the scripted-operator limitation; T3-style fresh/delayed/lost ordering re-verified under the feedback-driven channel. Multi-bus grid (e.g., IEEE 9-bus) and full switching-level EMT validation are identified as future integration work, not scheduled milestones |

##### Responsible-design considerations

Three commitments govern how this prototype's results may be used. (1) **Label, don't launder:** every artifact records its parameter set, seed, and code revision; simulated components are named as simulated in Section 4, so a reader cannot mistake a model output for a facility measurement. (2) **Report failures as data:** unstable runs, validation rejections, and energy-check flags are written to artifacts and counted in the benchmark — the tool never smooths over a bad outcome, which is what makes its "ok" results meaningful. (3) **Bound the claims:** conclusions are stated for one deterministic step, one parameter set, and the control bandwidth of an averaged model; anything beyond that is labeled a hypothesis or deferred work, per the evidence/assumption split in Section 1.

---

#### 12 Revision history and references

##### Revision history
The following table documents the design evolution across course milestones.

| Revision Date | Changes to Design Document | Reason and Supporting Evidence |
| ------ | ------ | ------ |
| November 5, 2026 (Initial) | Created initial Section 1 problem formulation, operational scope, concrete scenario, stakeholder impact table, progress note, and foundational references. | Initial submission for Deliverable 1 meeting CSC 59866 schedule requirements. |
| November 5, 2026 (Revision) | Refined problem narrative, added operational workflow context diagram (Figure 1), expanded stakeholder needs links, and updated Section 12 listings. | Incorporated visual diagram requirements and handbook template alignment. |
| November 13, 2026 (Assignment 2) | Formalized Section 2 system specification with functional requirements, a correctness invariant, and a proposed latency target; drafted Section 3 approach comparison; added controls reference [6]. | Deliverable 2: requirements and possible solutions. |
| November 20, 2026 (Scope revision) | Narrowed Semester I scope per Assignment 1 feedback: one deterministic load step, one reduced converter-plus-storage model, one SMIB grid model; added the distributed operator-to-scheduler power-budget message channel; labeled the outage scenario illustrative; added NERC/ESIG/Manchester evidence; rewrote Sections 2–3 requirements and comparison; added two proposed decision records. | Assignment 1 feedback: scope too broad, missing distributed interaction, scenario lacked stakeholder evidence. |
| November 20, 2026 (Assignment 2 feedback) | Renamed file to DESIGN.md; corrected Pratt citation to verified INTELEC 2007 paper; added reference cases S (expected stable) and U (expected unstable) with pre-stated tolerances and independent-check requirement; rewrote C1 energy check with explicit signed terms including battery storage; labeled example outputs as illustrative until recorded; replaced comparison-table runtime verdicts with hypotheses tied to one common planned benchmark; named the operator budget-issuance and scheduler job-admission decisions; fixed image paths to `images/`. | Assignment 2 feedback: unsupported performance verdicts, missing reference cases, inconsistent energy terms, broken source link, wrong filename. |
| November 20, 2026 (Assignment 3) | Selected Approach 2 and accepted both decision records; added Section 4 context/architecture views with Figure 2; added Section 5 component table and the F4 `deliver_budget_and_admit` contract; ran the Section 9 feasibility spike (`evidence/feasibility_step.py`) and recorded actual results: case S stable, case U flagged unstable, dynamic-vs-ZIP gap ~979 V with stated artifact caveat; added required fixes (battery SOC/recharge, C1 loss accounting, plausibility status). | Deliverable 3: which solution, how parts cooperate, one critical interface, and a real feasibility experiment. |
| November 27, 2026 (Assignment 4) | Resolved Section 5 interface TBDs (job model, exceedance reference, `no_budget` policy, RNG seeding); completed Section 6 with nine records, ownership, rules, and persistence; completed Section 7 with pseudocode, normal/interrupted/overlap sequences, and the `deliver_budget_and_admit` operation flow (Figure 3); completed Section 8 with four adverse scenarios, two misuse cases, and the selected dropped-message demonstration; drafted Section 10 with five pre-registered tests (T2 honestly expected to fail until SOC fix); refined Section 9 path and drafted Section 11 risks/maintenance; regenerated Figure 2 as Mermaid-rendered SVG. | Deliverable 4: what data and steps produce the required behavior, including when something goes wrong. |
| December 6, 2026 (Assignment 5) | Implemented the working path (`simulator/` package + `configs/` + `evidence/run_all.py` + CI workflow + `README.md`); added `e_batt` SOC state with tapered gating and a new `x_v` DC-bus trim (7-state model); corrected the C1 loss bookkeeping (removed double-counted `R_G i_g²` upstream of the PCC measurement point); recorded observed results for T1–T5 (T2 passes at ≈0 — pre-registered "expected fail" revised with root cause documented); T3 ordering met exactly as pre-registered; added benchmark (0.8–1.2 s wall, ~13.7k `nfev`, inside the 5 s target); fixed Section 8 test cross-references (were off by one) and reconciled Sections 4–6 state lists with the built model. | Deliverable 5: what does a small implementation actually do — working path, initial evidence, honest failures. |
| December 11, 2026 (Assignment 6) | Finalized all twelve sections: header/deadlines updated; progress note rewritten for final state; Section 3 comparison verdicts converted from hypotheses to observed results (+439.8 V delta cited); Section 9 placeholder wording updated to recorded measurements; Section 10 test-spec heading de-drafted; Section 11 completed — risks finalized, recovery consolidated, battery-recharge future change expanded into a components/interfaces/data/tests table, Semester II milestones converted to a dependency + completion-criteria table, responsible-design considerations added; feedback record, open questions, and supporting media updated; result figures (`evidence/figures/*.png` via `evidence/plot_results.py`) added and embedded in Section 10. Post–Deliverable-5 commit corrections (figures, hosted-CI record, consistency fixes) were identified at the December 7 presentation. | Deliverable 6: can someone understand, reproduce, and continue this project — final reconciliation and continuation plan. |
| December 13, 2026 (Scope trim) | Reduced Semester II scope to match one-student capacity: milestone 3 shrunk from a full stochastic workload generator to a two-mode workload (Poisson arrivals or on/off bursts); milestone 5 reduced from multi-bus + adaptive scheduling to adaptive scheduling only (SMIB retained; IEEE 9-bus and EMT validation identified as future integration work, since Semester II is the final semester); Section 1 Semester II scope paragraph updated to match; added "Scoped contribution goal" subsection framing the two-semester deliverable as a validated slice of each of the three research thrusts. | Feasibility review: made it a more realistic semester capacity; dependency ordering preserved — recharge (1) and parameters (2) still gate everything downstream. |

##### Feedback response record

| Prior feedback item | Substantive revision made | Consistency check |
| ------ | ------ | ------ |
| Assignment 1: scope too broad; missing distributed interaction; scenario lacked stakeholder evidence | Narrowed to one step/model/grid/message; added operator service + scheduler + failable channel; added NERC/ESIG/Manchester sources; labeled scenario illustrative | Sections 1, 2, 3, 4 all describe the same four-part prototype; stakeholder table links to F1–F4 |
| Assignment 2: unsupported verdicts, missing reference cases, inconsistent energy terms, wrong filename/link | Renamed to DESIGN.md; added cases S/U; rewrote C1 with signed terms; verdicts → hypotheses; fixed Pratt citation | Section 2 acceptance checks match Section 9 spike statuses (`ok`/`UNSTABLE`) |
| Assignment 3 guidance: justify selection, show cooperation, one critical interface, real experiment | Selected Approach 2; added Figure 2 architecture; added `deliver_budget_and_admit` contract linked to F4; ran and recorded the spike | Section 3 decision consequences match Section 9 findings (battery SOC, energy gap) |
| Assignment 2 feedback (carried forward): settling needs reference cases; energy check needs signed terms | Case U behavior implemented as the `UNSTABLE/NONPHYSICAL` plausibility status in Section 7/8 and test T4; `e_batt` added as a signed SOC record in Section 6 feeding `ΔE_stored` | Section 6 `ConverterState.e_batt` and Section 10 T2 both reference the same C1 formula |
| Deliverable 4 checkpoint: resolve interface details, cover failure behavior, pre-register tests | Section 5 TBDs resolved; Sections 6–8 completed; T2 pre-registered as expected-fail rather than tuned to pass | Test table T1–T5 maps to F1–F4 and C1; exceedance semantics in Section 5 match Section 6 `SchedulerState` fields |
| Assignment 5: working path + initial evidence + benchmark + reconciliation | Built `simulator/` end-to-end; ran all five tests; recorded benchmark vs. spike baseline; reconciled Sections 4–6 with the built model (added `e_batt`, `x_v`; clarified `P_load` semantics); fixed Section 8 test cross-references; updated Section 11 with real run/recovery instructions | Section 9 recorded-results table matches `results/*/metrics.json`; Section 10 statuses cite `run_id`s; Section 11 startup commands verified locally |
| Assignment 5 presentation guidance (instructor communique, Dec 7): 6-minute cap; focus on coverage of weekly work and technical reasoning | Final talk led with the two-week arc (spike → working path) and gave the energy-imbalance root cause and `x_v` trim the most time; feedback question asked on F3 comparison scope | Speech structure recorded in session notes; F3 steady-state-form question carried into open questions below |
| Assignment 6: final package — reconcile twelve sections, resolve key issues, complete Section 11, update records, package check | Converted Section 3 verdicts to observed; expanded Section 11 (future-change table, milestone dependencies/criteria, responsible-design); added result figures; updated header, progress note, feedback record, revision history | Section 11 now has startup/diagnosis/recovery + future change + milestones + risks; all "draft" labels removed; checklist below self-audited |

**Unresolved and partial feedback items:** (a) **Battery recharge — deferred, not resolved.** It is the most important known defect (depletion collapses the DC bus) but is explicitly Semester II milestone 1 with a defined completion criterion (T6); the 6-week scope did not allow it. (b) **Parameter sourcing — partial.** All electrical values remain assumed placeholders; milestone 2 schedules the citation/sweep work. (c) **F3 steady-state-only comparison — pending.** The ZIP baseline is algebraic, so peak-deviation/settling-time comparison is reported for the dynamic model only; flagged to the instructor on December 7, treated as acceptable unless feedback says otherwise (documented in Section 9 reconciliation note (c)). (d) **`x_v` trim gains untuned — acknowledged.** Chosen for stability, not optimality; labeled in the Section 11 risk table. The C1 energy imbalance is resolved (≈0 on `case-s`), with the honest finding that its root cause was bookkeeping (double-counted `R_G i_g²`) plus missing DC-bus regulation — not missing SOC alone; the pre-registered "expected fail" and its revision are both preserved in Section 10. The dynamic-vs-ZIP gap narrowed from ~979 V (spike) to +439.8 V once the battery stopped being an infinite source — the honest gap is now measured, and its parameter sensitivity is open work (milestone 2).

##### Open questions
The following table tracks active engineering uncertainties, their significance, and planned actions.

| Open Question | Why It Matters | Next Action |
| ------ | ------ | ------ |
| ~~Does a delayed or lost power-budget message measurably increase budget exceedance and queued work versus a fresh message?~~ **Answered (Deliverable 5):** yes — exceedance 0 < 40 < 45 MW·s and queue delay 4.0 > 1.0 > 0 job·s across fresh/delayed/lost; delayed and lost runs additionally drove `v_dc` into flagged-unstable transients | This was the distributed-systems question the prototype exists to answer | Closed by `results/t3-*`; Semester II can ask sharper variants (retry policies, partial staleness) |
| Does the single reduced converter-plus-storage model produce a peak voltage deviation at the PCC measurably different from the static ZIP baseline for the same step? | Partially answered twice: spike gap ~979 V (inflated by infinite battery); full pipeline gap **+439.8 V** with bounded SOC — the honest gap is now measured but its parameter sensitivity is unknown | Re-run the comparison across a small parameter sweep — now scheduled as Semester II milestone 2 |
| Do the illustrative step parameters (20 MW, millisecond ramp) sit in a realistic range for AI cluster ramps? | All scenario numbers are placeholders until justified; wrong magnitudes would invalidate the voltage-deviation comparison | Cite ramp-rate data from NERC/ESIG reports or label parameters explicitly as assumptions in results. |

##### Assistance and reuse
This design document synthesizes research and state-space modeling formulations authored by Patience Divine Aimee IZERE for CSC 59866. Python code development reuses open-source libraries including NumPy and SciPy (`solve_ivp`/LSODA) under standard academic license terms; the discrete-event ordering is a small hand-rolled priority queue (SimPy was considered and dropped as unnecessary at this event count — recorded in the Deliverable 5 revision). No proprietary simulation software or uncredited external designs are used.

##### References
Each entry links to the specific work (paper, standard, report, or documentation page) it cites; where a work is paywalled, the link opens the publisher's official abstract page.

1. <a id="1-middlebrook-r-d-1976"></a> **Middlebrook, R. D.** (1976). "Input Filter Considerations in Design and Application of Switching Regulators." *IEEE Power Electronics Specialists Conference (PESC)*, pp. 366–382. [Semantic Scholar Record](https://www.semanticscholar.org/paper/An-Energy-Buffer-for-Controllable-Input-Impedance-Gutierrez-Lindahl/2368f0db40bba8edd7d81ff25889be99a6f2cf82). Supports Section 1 impedance interaction problem, Section 2 requirement F2, and Section 3 architectural comparison.
2. <a id="2-pratt-a-kumar-p--aldridge-t-2007"></a> **Pratt, A., Kumar, P., & Aldridge, T. V.** (2007). "Evaluation of 400V DC Distribution in Telco and Data Centers to Improve Energy Efficiency." *Proc. INTELEC 2007 – 29th International Telecommunications Energy Conference*, pp. 32–39. [IEEE Xplore Record](https://doi.org/10.1109/INTLEC.2007.4448733). Supports Section 1 distribution architectures, Section 2 baseline comparison, and Section 3 Approach 1.
3. <a id="3-ieee-power--energy-society-pes-2022"></a> **IEEE Power & Energy Society (PES)** (2018, 2022). *IEEE Std 1547-2018* and *IEEE Std 2800-2022 — Interconnection and Interoperability of Distributed Energy Resources and Large Inverter-Based Resources*. [IEEE Std 2800 page](https://standards.ieee.org/ieee/2800/10453/) (paywalled; abstract page only). Supports Section 1 grid compliance standards.
4. <a id="4-us-national-science-foundation-nsf-2026"></a> **U.S. National Science Foundation (NSF), Directorate for Engineering** (2026). *Energy, Power, Control, and Learning (EPCL) — Program Solicitation NSF 26-514*. [NSF solicitation page](https://www.nsf.gov/awardsearch/show-award?AWD_ID=2624228). Supports Section 1 scientific problem significance.
5. <a id="5-simpy-development-team-2024"></a> **SimPy Development Team** (2024). *SimPy Documentation — Process and Environment* (v4.1.2). [SimPy readthedocs](https://simpy.readthedocs.io/en/latest/). Considered for the discrete-event scheduler/message channel; **not used** — a hand-rolled priority queue replaced it (Deliverable 5 revision note).
6. <a id="6-astrom-k-j-and-murray-r-m-2021"></a> **Åström, K. J., & Murray, R. M.** (2021). *Feedback Systems: An Introduction for Scientists and Engineers*, 2nd ed. Princeton University Press. [Free online edition](https://www.cds.caltech.edu/~murray/books/AM08/pdf/fbs-modeling_24Jul2020.pdf). Supports the state-space modeling and feedback-control methods in Approach 2.
7. <a id="7-nerc-2024"></a> **North American Electric Reliability Corporation (NERC)** (2024). *Characteristics and Risks of Emerging Large Loads* (Reliability Standards Committee white paper). [NERC PDF](https://www.nerc.com/globalassets/who-we-are/standing-committees/rstc/3_doc_white-paper-characteristics-and-risks-of-emerging-large-loads.pdf). Supports Section 1 stakeholder evidence: large loads can ramp in seconds and stress voltage/frequency regulation; operators need ramp-rate information.
8. <a id="8-esig-2026"></a> **Energy Systems Integration Group (ESIG)** (2026). *Reliability Impacts of Large Loads*. [ESIG Report PDF](https://www.esig.energy/wp-content/uploads/2026/07/ESIG-Large-Loads-Reliability-Impacts-report-2026a.pdf). Supports Section 1 evidence that large loads' rapid power changes can materially affect voltage stability; also context for the deferred EMT approach.
9. <a id="9-al-kez-d--foley-a-2025"></a> **Al Kez, D., & Foley, A.** (2025). "Instability Risks from Programmable AI Load Ramping in Low-Inertia Grids." *SSRN preprint* (University of Manchester). [Manchester record](https://research.manchester.ac.uk/en/publications/instability-risks-from-programmable-ai-load-ramping-in-low-inerti/). Reported study (not an incident report) modeling AI training load ramps and voltage/frequency stress on a test grid.

##### Supporting media and evidence
* **Workflow Diagram (Figure 1):** `images/ai_load_to_grid_workflow.png` — Visual schematic illustrating the sequence from AI cluster workload dispatch through multi-stage power electronic conversion to utility PCC grid interface, and where the operator-to-scheduler coordination gap sits.
* **Architecture Diagram (Figure 2):** `images/architecture_overview.svg` — Context and main-running-parts view rendered from the editable Mermaid source `evidence/architecture_overview.mmd` (re-render with `npx -y @mermaid-js/mermaid-cli -i evidence/architecture_overview.mmd -o images/architecture_overview.svg`). An earlier PNG version (`images/architecture_overview.png`, generator `evidence/make_architecture_diagram.py`) is kept as a fallback for viewers that do not render SVG.
* **Feasibility spike (Section 9 evidence):** `evidence/feasibility_step.py` — averaged converter+storage + SMIB grid step-response script; recorded output quoted in Section 9.
* **Working-path simulator (Deliverable 5):** `simulator/` (`config.py`, `records.py`, `channel.py`, `scheduler.py`, `electrical.py`, `metrics.py`, `runner.py`, `cli.py`) — the end-to-end prototype; run via `python -m simulator run configs/<name>.json`.
* **Test configs:** `configs/case_s.json`, `configs/case_u.json`, `configs/t3_fresh.json`, `configs/bad_{budget,loss,step}.json` (the T3 delayed/lost variants are generated by `evidence/run_t3.py`).
* **Evidence runners:** `evidence/run_t3.py` (T3 three conditions + ordering check), `evidence/run_all.py` (full Deliverable-5 evidence set; CI entry point).
* **Run artifacts:** `results/case-s/`, `results/case-u/`, `results/t3-{fresh,delayed,lost}/` — each with `config.json` (incl. versions + seed), `timeseries.csv`, `metrics.json`, `scheduler_report.json`, `run_log.txt`.
* **Package docs:** `README.md` (setup, run instructions, real-vs-simulated list, known limitations); `requirements.txt` (pinned); `.github/workflows/ci.yml` (CI check — hosted run #1 green, 2026-12-06).
* **Result figures (Section 10):** `evidence/figures/case_s_timeseries.png` (T1 normal run: `v_pcc` dynamic vs. ZIP baseline, `v_dc`, power traces), `evidence/figures/t3_message_conditions.png` (T3 adverse comparison — embedded in Section 10), `evidence/figures/case_u_unstable.png` (T4 collapse). All generated by `evidence/plot_results.py` from `results/*/`.
* **Impedance sketch (supporting, later sections):** `images/impedance_resonance.svg` — Editable sketch of overlapping source/load impedance magnitudes and phase for the deferred impedance-ratio discussion.
* **Operation Flow Diagram (Figure 3):** `images/budget_flow.svg` — Rendered from editable Mermaid source `evidence/budget_flow.mmd` (re-render with `npx -y @mermaid-js/mermaid-cli -i evidence/budget_flow.mmd -o images/budget_flow.svg`). A static image is used instead of an inline Mermaid block because client-side Mermaid rendering loads slowly on GitHub.

##### Final document check
* [x] Terms and examples make the project understandable to a beginner.
* [x] All twelve sections contain project-specific content.
* [x] Requirements connect to design and tests.
* [x] Architecture, components, data, and algorithms agree.
* [x] Targets and plans are separate from observations.
* [x] Tables, images, pseudocode, references, and evidence links render correctly.
* [x] Images have alternative text, captions, and readable labels.
* [x] Run instructions and evidence support reproduction.
* [x] I am prepared to present my work and orally review the same selected group mate.
* [x] Remaining work and maintenance needs are explicit.
* [x] Instructional placeholders are removed from the final submission.
