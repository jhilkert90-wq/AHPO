# Adaptive Hydraulic Pump Optimizer (AHPO)

A Home Assistant integration that learns the optimal charge-pump speed for hydraulically
decoupled heating/cooling systems (buffer tank / hydraulic separator) by minimizing the
**spread error** `e = ΔT_primary − ΔT_secondary` across the hydraulic separator.

Not a PID controller. Not a temperature controller. It builds a characteristic map
(outdoor temperature × compressor frequency → optimal pump speed) from observed behavior,
then fine-tunes it online with hill climbing once enough confidence has been built up for a
given operating point. COP/EER is computed and logged as a byproduct — it is no longer the
optimization target (COP is confounded by compressor frequency and absolute temperature level,
variables the charge pump cannot control).

## Status

Pre-release skeleton (Home Assistant integration Milestones 1-4 implemented; not yet
validated on a real system). See `Adaptive hydraulic pump optimizer v2.md` for the full
project spec, and `ahpo_sim/` for the historical-data simulator used to design and test
the optimization core before wiring it into Home Assistant.

Repository version: `2026.12.3` (tracked in `/VERSION`, `/CHANGELOG.md`, and `/docs/MEMORY_BANK.md`)

## Hot-water (HW) strategy

When the mapped operating-mode entity reports `hw` (configurable; `dhw`, `hotwater`, `warmwasser` are also accepted), a separate strategy replaces learning/COP/map updates:

- Target: primary flow temperature = HW target temperature (sensor `dhw_target_temp`) + offset (default 1 K) while the compressor runs. Flow too hot -> pump faster; too cold -> slower (P-controller with deadband and step limit).
- Compressor below the minimum frequency (e.g. 0 Hz): the pump runs at the adjustable `dhw_standby_speed` (%).
- Own control interval `dhw_control_interval_s` (1-60 s), independent of the heat/cool cadence and averaging/settling times. Standby speed and interval are also available as `number` entities.
- Leaving HW mode resets the HW controller; heat/cool restarts with its normal settling/averaging.

## Flow balance (observe-only, heating)

AHPO also learns, in the background, how much water the heating circuit moves and derives the
primary flow that suits it. **It only displays the result and never writes the pump speed.** The
existing Phase A/B control is unchanged and still writes when it is active; set *Phase override* to
`passive` if AHPO must not move the pump at all.

- Heat balance: `Vp * (dTp - b) = Vs * dTs + M * dTm/dt`. `Vp` and the temperatures are measured;
  the heating-circuit flow `Vs`, the sluggish water volume `M` and the offset `b` of the primary
  supply sensor (sensor error or pipe heat loss) are learned (Kalman filter over 5-minute windows).
- Return balance: while the pump moves more than the heating circuit, hot water flows back and the
  primary return rises by `dTr` above the secondary return. Then `Vs = Vp * (1 - dTr / dTs)`, which
  does not need the primary supply sensor. This separates `Vs` from `b`, so the pump has to run
  faster than the heating circuit now and then (compressor starts usually do that). Without it the
  status usually stays at "lernt".
- Target: `Vs` plus a margin (default 7 %). The target pump speed assumes flow proportional to
  speed, so it is an estimate.
- Learning pauses after a disturbance and the last target is held. Minimum waits: defrost 15 min
  (counted from the return of a positive primary spread, also without a blocking entity), hot
  water / compressor start 15 min, detected valve change 10 min, power change 5 min, pump change
  3 min. The wait grows with the learned water volume and until the primary spread is steady.
- A valve change is detected by itself: six consecutive windows (30 min) more than 10 % off in the
  same direction. The flow is then relearned, and no target is shown until it is ready. Smaller
  changes are followed slowly.
- Requires the primary flow rate in l/min. A constant offset of the primary supply sensor and
  between the two return sensors is learned; an offset of the secondary supply sensor is not.

## Data export

The button *Daten exportieren* writes a ZIP and posts a notification with a download link (valid
for 24 hours, or until Home Assistant restarts). It contains:

- `history.csv`: every recorded state change of all mapped entities and of AHPO's own entities
  within *Export-Zeitraum*, as `time, signal, value` (UTC).
- `ahpo_state.json`: settings, entity mapping, characteristic maps and the learned flow balance.
- `decisions.jsonl`: the decision log, if it is enabled.

The history comes from the Home Assistant recorder, so it also covers the time before the export
was added. It reaches back as far as the recorder keeps data (`purge_keep_days`, 10 days by
default), and entities excluded from the recorder are missing. The latest ZIP stays in
`ahpo_export/` in the configuration directory; the next export replaces it.

## What survives a restart or update

Characteristic maps and the learned flow balance are saved every 5 minutes and on shutdown.
Options, *Phase override* and all number settings are kept as well. Measured values such as COP
show the last value until a new one is available. After a restart the flow balance keeps its
target but settles again before it continues to learn.

## Two parts of this repository

- **`ahpo_sim/`** - standalone Python simulator (no Home Assistant dependency) that
  replays historical InfluxDB/CSV export data to validate the spread-error calculation,
  characteristic map, Phase A/B transition logic, and the hill-climbing optimizer.
  See "Running the simulator" below.
- **`custom_components/adaptive_hydraulic_optimizer/`** - the actual Home Assistant
  (HACS-installable) integration, built on the same optimization core.

## Core idea: Phase A / Phase B

- **Phase A (passive/shadow mode)**: AHPO only observes your heat pump's native pump
  control and builds the characteristic map from real operating data - it never writes
  the pump speed.
- **Phase B (active optimization)**: AHPO takes over the charge-pump speed and runs
  hill climbing to fine-tune it, per characteristic-map cell.
- The switch from A to B is **manual** in this integration (via the "Phase override"
  select entity, or the `set_phase_override` service) - there is no automatic detection
  of "native control active", since not every heat pump exposes such a signal.

## Installation (HACS)

1. Add this repository as a custom repository in HACS (category: Integration).
2. Install "Adaptive Hydraulic Pump Optimizer" and restart Home Assistant.
3. Go to **Settings -> Devices & Services -> Add Integration** and search for it.
4. In the config flow, map each required signal to an existing entity:
   - Primary flow/return temperature, primary flow rate
   - **Secondary flow/return temperature** (buffer/separator secondary side — required for spread-error calculation)
   - Total electrical power, compressor frequency, outdoor temperature
   - Charge pump speed — measured input (**required**; sensor/number/input_number)
   - Charge pump speed — writable setpoint (**optional general fallback**; `number` or `input_number`)
   - Optional writable charge-pump setpoint overrides for **heating**, **cooling**, and **DHW** (`number` or `input_number`)
     - Each mode uses its override when configured, otherwise it falls back to the general setpoint. If neither is configured, no pump writes are made.
   - Operating mode (`heat` or `cool`, plus the configured DHW state), error status

### Operating mode requirement

- AHPO only calculates/optimizes when operating mode is exactly `heat` or `cool`.
- Any other operating-mode state pauses calculation/optimization for that tick until
  the mode returns to `heat` or `cool`.
- The spread error `e = ΔT_primary − ΔT_secondary` is signed: `e > 0` means the pump
  is too slow (primary spreads more than secondary → mixing loss); `e < 0` means too fast.
  The optimizer drives `e` toward zero. COP/EER is computed using `abs(VL-RL)` and logged
  per cell as an informational byproduct — it no longer influences the optimization target,
  confidence formula, or map weighting.

## Entities provided

- **Sensors**: spread error (`e = ΔT_primary − ΔT_secondary`, the optimization target),
  current COP (log), averaged COP (log), optimal charge pump speed, confidence score,
  operating phase, active-cell fraction
- **Sensors, flow balance (display only)**: status, learned heating-circuit flow, learned sluggish
  water volume, target primary flow, target pump speed
- **Select**: Phase override (automatic / passive / active)
- **Number**: confidence threshold (Phase A -> B)
- **Buttons**: reset characteristic map, reset confidence, export data (*Daten exportieren*)
- **Number**: export period in days (*Export-Zeitraum*, default 14)

## Services

- `reset_characteristic_map`, `reset_confidence`
- `set_phase_override` (`automatic` / `passive` / `active`)
- `export_characteristic_map` (writes the learned map to a JSON file)

## Safety fallbacks

AHPO automatically falls back to Phase A (passive) if:
- a mapped sensor becomes unavailable,
- the mapped error-status entity turns on, or
- writing the charge-pump-speed entity fails (e.g. lost write permission) -
  it recovers automatically once writes succeed again.

## Running the simulator

```powershell
python -m ahpo_sim.simulate --export-map ahpo_sim/output/characteristic_map.csv
```

See `ahpo_sim/config.py` for all tunable parameters (column mapping, settling/averaging
timing, confidence thresholds, optimizer step sizes).

For simulation data, operating mode must resolve to `heat` or `cool` (or supported
numeric mode codes mapped in `ahpo_sim/config.py`); rows with other mode values are skipped.

## Development

Use the same install/test path as CI:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .[dev]
pytest -q
python scripts/sync_repo_metadata.py
```

On Windows PowerShell, activate the environment with `.venv\Scripts\Activate.ps1`.

## License

Not yet specified - add a `LICENSE` file before publishing this repository publicly.
