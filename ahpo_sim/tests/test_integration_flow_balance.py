"""Tests for the observe-only flow balance and its coordinator integration."""
from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone

import pytest

# Importing the HW tests installs the Home Assistant stubs.
from ahpo_sim.tests.test_integration_hw_strategy import _Hass, _State, coord_mod
from custom_components.adaptive_hydraulic_optimizer.core import flow_balance as fb
from custom_components.adaptive_hydraulic_optimizer.core.characteristic_map import CharacteristicMap
from custom_components.adaptive_hydraulic_optimizer.core.phase_manager import Phase, PhaseManager
from custom_components.adaptive_hydraulic_optimizer.learning import LearningEngine

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
WATT_PER_LPM_K = 1.163 * 60.0
STEP_S = 5


class Plant:
    """Two-layer separator with a slow floor circuit, lagging and 0.1 K rounded sensors."""

    def __init__(self, storage_l: float = 80.0, seed: int = 1) -> None:
        self.storage = storage_l
        self.top, self.bottom, self.floor = 33.0, 30.0, 28.0
        self.sensors = [36.0, 30.0, 33.0, 30.0]
        self.random = random.Random(seed)

    def step(self, power_w: float, primary: float, secondary: float) -> list[float]:
        layer = self.storage / 2.0
        excess = primary - secondary
        mixing = excess * (self.top if excess > 0 else self.bottom)
        supply = self.bottom + power_w / WATT_PER_LPM_K / primary
        floor_heat = 0.6 * WATT_PER_LPM_K * secondary * (self.top - self.floor)
        back = self.top - floor_heat / (WATT_PER_LPM_K * secondary)
        actual = [supply, self.bottom, self.top, back]
        minutes = STEP_S / 60.0
        self.top += (primary * supply - secondary * self.top - mixing) / layer * minutes
        self.bottom += (secondary * back - primary * self.bottom + mixing) / layer * minutes
        self.floor += (floor_heat - 250.0 * (self.floor - 20.0)) / (3600.0 * 250.0) * STEP_S
        for index, value in enumerate(actual):
            self.sensors[index] += (value - self.sensors[index]) * STEP_S / 60.0
        return [round((v + self.random.gauss(0, 0.03)) * 10) / 10 for v in self.sensors]


def _run(estimator, hours, start_h=0.0, plant=None, power=lambda h: 4000.0, secondary=lambda h: 13.2,
         frequency=lambda h: 30.0, event=lambda h: None, primary=lambda h: 19.8, supply_offset=0.0):
    plant = plant or Plant()
    trace = []
    for i in range(int(hours * 3600 / STEP_S)):
        hour = start_h + i * STEP_S / 3600.0
        now = T0 + timedelta(hours=hour)
        flow = primary(hour)
        temps = plant.step(power(hour), flow, secondary(hour))
        temps[0] += supply_offset
        reason = event(hour)
        if reason:
            estimator.disturb(now, reason)
        else:
            estimator.observe(now, flow, *temps, frequency(hour), 60.0 * flow / 19.8)
        trace.append((hour, estimator.status, estimator.secondary_flow, estimator.target_primary_flow,
                      temps[0] - temps[1]))
    return plant, trace


def test_learns_flow_and_target() -> None:
    e = fb.FlowBalanceEstimator()
    assert e.target_primary_flow is None and e.target_pump_speed is None
    _run(e, 3)
    assert e.status == fb.STATUS_READY
    assert e.secondary_flow == pytest.approx(13.2, rel=0.02)
    assert e.target_primary_flow == pytest.approx(13.2 * 1.07, rel=0.02)
    assert e.target_pump_speed == pytest.approx(60.0 * 13.2 * 1.07 / 19.8, rel=0.02)


@pytest.mark.parametrize("storage", [20.0, 80.0])
def test_power_steps_wait_and_learn_the_storage(storage) -> None:
    e = fb.FlowBalanceEstimator()
    high = lambda h: int(h // 2) % 2 == 1
    _, trace = _run(e, 10, plant=Plant(storage), power=lambda h: 5000.0 if high(h) else 3000.0,
                    frequency=lambda h: 50.0 if high(h) else 30.0)
    assert all(abs(t[2] / 13.2 - 1) < 0.06 for t in trace if t[0] > 1.5)
    assert e.secondary_flow == pytest.approx(13.2, rel=0.03)
    assert all(t[1] == fb.REASON_POWER for t in trace if 2.01 < t[0] < 2.08)
    assert e.storage_volume == pytest.approx(storage, rel=0.3)


def test_defrost_waits_from_the_return_of_a_positive_spread() -> None:
    e = fb.FlowBalanceEstimator()
    # No blocking entity: the negative spread alone must be enough.
    _, trace = _run(e, 4, power=lambda h: -5000.0 if 2.0 < h < 2.1 else 4000.0)
    last_negative = max(t[0] for t in trace if t[4] < 0)
    waiting = [t for t in trace if last_negative < t[0] < last_negative + 0.249]
    assert waiting and all(t[1] == fb.REASON_DEFROST for t in waiting)
    assert all(t[3] is not None for t in waiting)  # the learned target is held meanwhile
    assert e.status == fb.STATUS_READY
    assert e.secondary_flow == pytest.approx(13.2, rel=0.02)


def test_hot_water_waits_and_keeps_the_learned_flow() -> None:
    e = fb.FlowBalanceEstimator()
    dhw = lambda h: 2.0 < h < 2.8
    _, trace = _run(e, 7, power=lambda h: 1.0 if dhw(h) else 4000.0,
                    event=lambda h: fb.REASON_DHW if dhw(h) else None)
    assert all(t[1] == fb.REASON_DHW for t in trace if 2.01 < t[0] < 3.04)
    assert e.secondary_flow == pytest.approx(13.2, rel=0.02)


def test_valve_change_is_detected_and_relearned() -> None:
    e = fb.FlowBalanceEstimator()
    _, trace = _run(e, 5, secondary=lambda h: 13.2 if h < 3 else 16.0)
    assert any(t[1] == fb.REASON_VALVE for t in trace if 3 < t[0] < 4)
    assert e.status == fb.STATUS_READY
    assert e.secondary_flow == pytest.approx(16.0, rel=0.02)


def test_supply_sensor_offset_does_not_bias_the_flow() -> None:
    e = fb.FlowBalanceEstimator()
    # The pump runs below and above the heating-circuit flow, the supply sensor reads 0.5 K high.
    _run(e, 12, supply_offset=0.5, primary=lambda h: 19.8 if int(h) % 3 == 0 else 10.5)
    assert e.status == fb.STATUS_READY
    assert e.secondary_flow == pytest.approx(13.2, rel=0.03)
    assert e.supply_offset == pytest.approx(0.5, abs=0.1)


def test_flow_below_the_heating_circuit_alone_is_not_enough() -> None:
    e = fb.FlowBalanceEstimator()
    _run(e, 12, supply_offset=0.5, primary=lambda h: 10.5)
    assert not e.ready and e.target_primary_flow is None


def test_sensor_gap_and_invalid_values_wait() -> None:
    e = fb.FlowBalanceEstimator()
    _run(e, 2)
    e.observe(T0 + timedelta(hours=2.1), 19.8, 36, 33, 35, 30, 30, 60)
    assert e.status == fb.REASON_SENSOR
    e.observe(T0 + timedelta(hours=2.11), float("nan"), 36, 33, 35, 30, 30, 60)
    assert e.status == fb.REASON_SENSOR


def test_state_survives_restart_and_bad_data_is_ignored() -> None:
    e = fb.FlowBalanceEstimator()
    _run(e, 2)
    restored = fb.FlowBalanceEstimator()
    restored.from_dict(json.loads(json.dumps(e.to_dict())))
    assert restored.status == fb.REASON_START  # settles first ...
    assert restored.target_primary_flow == pytest.approx(e.target_primary_flow)  # ... but knows the target
    old = {**e.to_dict(), "variance": [[1.0, 0.0], [0.0, 1.0]]}  # 2026.12.2 without the offset
    del old["supply_offset"]
    restored.from_dict(old)
    assert restored.secondary_flow is None  # learned with a possible bias, so learn again
    restored.from_dict({"secondary_flow": "x"})
    assert restored.secondary_flow is None


def _coordinator(hass):
    keys = ("primary_flow_temp", "primary_return_temp", "primary_flow_rate", "electrical_power_total",
            "compressor_frequency", "outdoor_temp", "charge_pump_speed_input", "secondary_flow_temp",
            "secondary_return_temp", "operating_mode", "blocking_entity")
    entities = {key: f"s.{key}" for key in keys} | {"charge_pump_speed_output": "number.pump"}
    values = (35, 32, 19.8, 1000, 30, 0, 60, 35, 30.5, "heat", "off")
    for key, value in zip(keys, values):
        hass.states.d[f"s.{key}"] = _State(str(value))
    heat = CharacteristicMap()
    phases = PhaseManager(heat, global_override=Phase.PASSIVE)
    engine = LearningEngine(CharacteristicMap(), heat, phases)
    c = coord_mod.AhpoCoordinator(hass, entities, engine, phases)
    c.written = []
    c._async_write_pump_speed = lambda speed, mode=None: c.written.append(speed)
    return c


def test_coordinator_feeds_the_estimator_without_writing() -> None:
    hass = _Hass()
    c = _coordinator(hass)
    for i in range(1200):
        c._tick(T0 + timedelta(seconds=5 * i))
    assert c.flow_balance.status == fb.STATUS_READY
    assert c.flow_balance.secondary_flow == pytest.approx(19.8 * 3 / 4.5, rel=0.01)
    assert c.written == []


@pytest.mark.parametrize(("entity", "value", "reason"), [
    ("blocking_entity", "on", fb.REASON_DEFROST),
    ("operating_mode", "hw", fb.REASON_DHW),
    ("operating_mode", "Aus", fb.REASON_START),
    ("operating_mode", "cool", fb.REASON_START),
    ("compressor_frequency", "0", fb.REASON_START),
    ("primary_flow_rate", "unavailable", fb.REASON_SENSOR),
])
def test_coordinator_reports_disturbances(entity, value, reason) -> None:
    hass = _Hass()
    c = _coordinator(hass)
    for i in range(1200):
        c._tick(T0 + timedelta(seconds=5 * i))
    hass.states.d[f"s.{entity}"] = _State(value)
    c._tick(T0 + timedelta(seconds=6000))
    assert c.flow_balance.status == reason
    assert c.flow_balance.target_primary_flow is not None
