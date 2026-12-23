# CSC 59866 Senior Project I — Reduced-grid simulator prototype

Working path for `DESIGN.md` (Deliverable 5): one deterministic load step
through an averaged converter+storage model, an SMIB grid equivalent, a
simulated operator→scheduler power-budget channel (delay/loss), job
admission control, a static ZIP baseline, and artifact output.

## Requirements

- Python 3.11+ (developed on 3.14)
- `pip install -r requirements.txt` (numpy, scipy, matplotlib; pinned)

## Run

```bash
# normal step response (case S) — expect status "ok"
python -m simulator run configs/case_s.json

# undersized-battery adverse case — expect "UNSTABLE/NONPHYSICAL"
python -m simulator run configs/case_u.json

# budget-message conditions T3: fresh / delayed / dropped M-2
python evidence/run_t3.py

# invalid configs — each prints validation_error and writes no artifacts
python -m simulator run configs/bad_budget.json
python -m simulator run configs/bad_loss.json
python -m simulator run configs/bad_step.json
```

Artifacts are written to `results/<run_id>/`:
`config.json` (echo + environment versions), `timeseries.csv`
(t, v_pcc, p_grid, v_dc, p_admitted_mw, e_batt, p_batt_w, p_load_w),
`metrics.json`, `scheduler_report.json`, `run_log.txt`.

Re-run any artifact set with the same `rng_seed` for identical results.

## Figures

```bash
python evidence/plot_results.py   # writes evidence/figures/*.png
```

Regenerates the three result figures cited in `DESIGN.md` Section 10:
`case_s_timeseries.png` (normal run, dynamic vs ZIP),
`t3_message_conditions.png` (adverse comparison), `case_u_unstable.png`
(unstable-case collapse). Requires the results to exist first.

## What is real vs simulated

Real: Python code, SciPy LSODA solver, file artifacts.
Simulated: the grid (SMIB Thevenin equivalent), converters (cycle-averaged,
not switching-level), the message channel (delay/loss model, not a
protocol), operator and scheduler (software modules).

## Known limitations (see DESIGN.md Section 11)

- All electrical parameters are assumed placeholders, not measured values.
- The battery is sized to cover each scenario; depletion mid-run leads to
  DC-bus collapse (documented, deferred to Semester II recharge work).
- The averaged model cannot show switching harmonics.
