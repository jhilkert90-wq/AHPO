"""Observe-only estimator for the heating-circuit flow and the target primary flow.

Two balances of the hydraulic separator / buffer between the four sensors (all flows in
l/min, temperatures in K, the heat capacity of water cancels out):

    Heat:    Vp * (dTp - b) = Vs * dTs + M * dTm/dt
    Return:  Vp * (dTs - dTr) = Vs * dTs        only while Vp > Vs

Vp and the temperatures are measured. The heating-circuit flow Vs, the storage volume M (the
water that has to be warmed before a change shows up on the other side) and the supply
offset b are learned with a Kalman filter over averaged windows.

dTr is the primary minus the secondary return temperature. It is zero while Vp < Vs, because
the heat pump then only draws water from the heating circuit; that also reveals the offset
between the two return sensors. Above Vs hot water flows back and dTr rises. The return
balance does not use the primary supply sensor, so it separates Vs from b (sensor error or
heat loss of the supply pipe). Without a phase of Vp > Vs the two are hard to
tell apart and the result usually stays in the learning state.

The best primary flow is Vs plus a small margin: below Vs return water is mixed into the
supply, which raises the condensing temperature; far above Vs the primary return warms up
and the pump uses more power.

Vs does not depend on the heat output, so the last learned value stays valid while the
estimator waits for the system to settle after a disturbance (defrost, hot water, start,
power change, pump change, valve change). This module never writes a pump speed.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta

# Why the estimator is waiting.
REASON_START = "start"
REASON_DHW = "hot_water"
REASON_DEFROST = "defrost"
REASON_POWER = "power_change"
REASON_PUMP = "pump_change"
REASON_VALVE = "valve_change"
REASON_LOW_SPREAD = "low_spread"
REASON_SENSOR = "sensor_unavailable"

STATUS_LEARNING = "learning"
STATUS_READY = "ready"

WINDOW_MINUTES = 5.0
MAX_SAMPLE_GAP_SECONDS = 60.0
MIN_SPREAD_K = 0.5
PUMP_CHANGE_PERCENT = 3.0
PUMP_SETTLING_MINUTES = 3.0
MAX_ADAPTIVE_SETTLING_MINUTES = 30.0

# The primary spread must be steady before learning resumes.
STEADY_CHECK_SECONDS = 120.0
STEADY_MAX_CHANGE_K = 0.5

FLOW_LIMITS_L_MIN = (1.0, 200.0)
STORAGE_LIMITS_L = (0.0, 2000.0)
INITIAL_STORAGE_L = 50.0
INITIAL_FLOW_VAR = 25.0
INITIAL_STORAGE_VAR = 1.0e4
INITIAL_OFFSET_VAR = 0.36  # K^2
FLOW_DRIFT_VAR_PER_HOUR = 0.01
STORAGE_DRIFT_VAR_PER_HOUR = 25.0
OFFSET_DRIFT_VAR_PER_HOUR = 5.0e-5
OFFSET_LIMITS_K = (-2.0, 2.0)
HEAT_VAR = 4.0  # (l/min * K)^2 of one averaged window, heat balance
RETURN_VAR = 1.0  # the same for the return balance

# Return balance: needs a clear rise of the primary return above the secondary return.
RETURN_MIN_RISE_K = 0.4
RETURN_OFFSET_FLOW_RATIO = 0.9  # below this share of Vs the two returns must be equal
RETURN_OFFSET_WEIGHT = 0.05
RETURN_OFFSET_LIMIT_K = 0.5

# A valve change is assumed when consecutive windows miss the prediction the same way.
VALVE_DEVIATION = 0.10
VALVE_CONFIRM_WINDOWS = 6
READY_MIN_WINDOWS = 6
READY_MAX_RELATIVE_STD = 0.05


@dataclass(frozen=True)
class FlowBalanceSettings:
    """Tunable parameters; the times are minimum waiting times in minutes."""

    margin_percent: float = 7.0
    settle_defrost_minutes: float = 15.0
    settle_dhw_minutes: float = 15.0
    settle_power_minutes: float = 5.0
    settle_valve_minutes: float = 10.0
    power_change_hz: float = 3.0
    min_speed_percent: float = 15.0


class FlowBalanceEstimator:
    """Learns Vs and M online and derives the target primary flow and pump speed."""

    def __init__(self, settings: FlowBalanceSettings | None = None) -> None:
        self.settings = settings or FlowBalanceSettings()
        self.reset()

    def reset(self) -> None:
        """Forget everything that was learned."""
        self.secondary_flow: float | None = None
        self.storage_volume: float = INITIAL_STORAGE_L
        self.supply_offset: float = 0.0
        self.return_offset: float = 0.0
        self.windows: int = 0
        self.wait_reason: str | None = REASON_START
        self._var = [
            [INITIAL_FLOW_VAR, 0.0, 0.0],
            [0.0, INITIAL_STORAGE_VAR, 0.0],
            [0.0, 0.0, INITIAL_OFFSET_VAR],
        ]
        self._speed_per_flow: float | None = None
        self._settle_until: datetime | None = None
        self._last_update: datetime | None = None
        self._last_sample: datetime | None = None
        self._reference_frequency: float | None = None
        self._reference_speed: float | None = None
        self._recent_spread: deque[tuple[datetime, float]] = deque()
        self._deviations: list[float] = []
        self._window: list[tuple[datetime, float, float, float, float, float, float]] = []

    # --- Outputs -----------------------------------------------------------------

    @property
    def ready(self) -> bool:
        """True once enough consistent windows back the learned heating-circuit flow."""
        return (
            self.secondary_flow is not None
            and self.windows >= READY_MIN_WINDOWS
            and math.sqrt(self._var[0][0]) <= READY_MAX_RELATIVE_STD * self.secondary_flow
        )

    @property
    def status(self) -> str:
        """The reason for waiting, or whether the result is still being learned or ready."""
        if self.wait_reason is not None:
            return self.wait_reason
        return STATUS_READY if self.ready else STATUS_LEARNING

    @property
    def target_primary_flow(self) -> float | None:
        if not self.ready or self.secondary_flow is None:
            return None
        return self.secondary_flow * (1.0 + self.settings.margin_percent / 100.0)

    @property
    def target_pump_speed(self) -> float | None:
        """Speed for the target flow, assuming flow is proportional to speed (approximate)."""
        target = self.target_primary_flow
        if target is None or self._speed_per_flow is None:
            return None
        return min(100.0, max(self.settings.min_speed_percent, target * self._speed_per_flow))

    # --- Inputs ------------------------------------------------------------------

    def disturb(self, now: datetime, reason: str) -> None:
        """Report a disturbance; the waiting time restarts for as long as this is repeated."""
        until = now + timedelta(minutes=self._settling_minutes(reason))
        if self._settle_until is None or until >= self._settle_until:
            self._settle_until = until
            self.wait_reason = reason
        self._window = []

    def observe(
        self,
        now: datetime,
        primary_flow: float,
        primary_flow_temp: float,
        primary_return_temp: float,
        secondary_flow_temp: float,
        secondary_return_temp: float,
        compressor_frequency: float,
        pump_speed: float,
    ) -> None:
        """Feed one sample taken in heating mode with the compressor running."""
        values = (
            primary_flow, primary_flow_temp, primary_return_temp, secondary_flow_temp,
            secondary_return_temp, compressor_frequency, pump_speed,
        )
        if not all(math.isfinite(value) for value in values):
            self.disturb(now, REASON_SENSOR)
            return

        gap = None if self._last_sample is None else (now - self._last_sample).total_seconds()
        if gap is not None and gap < 0:
            return
        self._last_sample = now
        if gap is None or gap > MAX_SAMPLE_GAP_SECONDS:
            self._recent_spread.clear()
            self.disturb(now, REASON_START if gap is None else REASON_SENSOR)

        # Signed on purpose: a negative primary spread means the heat pump takes heat out.
        primary_spread = primary_flow_temp - primary_return_temp
        secondary_spread = secondary_flow_temp - secondary_return_temp
        self._recent_spread.append((now, primary_spread))
        while (now - self._recent_spread[0][0]).total_seconds() > STEADY_CHECK_SECONDS:
            self._recent_spread.popleft()

        if primary_spread < 0:
            self.disturb(now, REASON_DEFROST)
        elif min(primary_spread, secondary_spread) < MIN_SPREAD_K or primary_flow <= 0:
            self.disturb(now, REASON_LOW_SPREAD)

        if self._reference_frequency is None:
            self._reference_frequency = compressor_frequency
        elif abs(compressor_frequency - self._reference_frequency) >= self.settings.power_change_hz:
            self._reference_frequency = compressor_frequency
            self.disturb(now, REASON_POWER)
        if self._reference_speed is None:
            self._reference_speed = pump_speed
        elif abs(pump_speed - self._reference_speed) >= PUMP_CHANGE_PERCENT:
            self._reference_speed = pump_speed
            self.disturb(now, REASON_PUMP)

        if self._settle_until is not None:
            if now < self._settle_until or not self._spread_is_steady():
                return
            self._settle_until = None
            self.wait_reason = None

        # Storage temperature from the two separator outlets (top: supply, bottom: return).
        storage_temp = (secondary_flow_temp + primary_return_temp) / 2.0
        self._window.append(
            (
                now,
                primary_flow,
                primary_flow * primary_spread,
                secondary_spread,
                storage_temp,
                pump_speed,
                primary_return_temp - secondary_return_temp,
            )
        )
        if (now - self._window[0][0]) >= timedelta(minutes=WINDOW_MINUTES):
            window, self._window = self._window, []
            self._process_window(now, window)

    # --- Internals ---------------------------------------------------------------

    def _settling_minutes(self, reason: str) -> float:
        settings = self.settings
        minimum = {
            REASON_DEFROST: settings.settle_defrost_minutes,
            REASON_DHW: settings.settle_dhw_minutes,
            REASON_START: settings.settle_dhw_minutes,
            REASON_VALVE: settings.settle_valve_minutes,
            REASON_PUMP: PUMP_SETTLING_MINUTES,
        }.get(reason, settings.settle_power_minutes)
        if self.ready and self.secondary_flow:
            # A sluggish system gets more time: one exchange of the learned water volume.
            exchange = self.storage_volume / self.secondary_flow
            return max(minimum, min(MAX_ADAPTIVE_SETTLING_MINUTES, exchange))
        return minimum

    def _spread_is_steady(self) -> bool:
        samples = [spread for _, spread in self._recent_spread]
        half = len(samples) // 2
        if half == 0:
            return False
        first = sum(samples[:half]) / half
        second = sum(samples[half:]) / (len(samples) - half)
        return abs(second - first) <= STEADY_MAX_CHANGE_K / 2.0

    def _process_window(
        self, now: datetime, window: list[tuple[datetime, float, float, float, float, float, float]]
    ) -> None:
        # Trapezoidal time averages, so irregular sample spacing does not bias the result.
        duration = (window[-1][0] - window[0][0]).total_seconds()
        means = [0.0] * 6
        for before, after in zip(window, window[1:]):
            share = (after[0] - before[0]).total_seconds() / duration
            for index in range(6):
                means[index] += share * (before[index + 1] + after[index + 1]) / 2.0
        flow, heat, secondary_spread, _, speed, return_rise = means
        slope = self._slope_per_minute([(sample[0], sample[4]) for sample in window])

        if self.secondary_flow is None:
            self.secondary_flow = self._limit(
                (heat - flow * self.supply_offset - self.storage_volume * slope) / secondary_spread,
                FLOW_LIMITS_L_MIN,
            )
        self._speed_per_flow = speed / flow

        deviation = heat - (
            self.secondary_flow * secondary_spread
            + self.storage_volume * slope
            + self.supply_offset * flow
        )
        if self.ready and self._valve_changed(now, deviation / heat):
            return
        self._drift(now)
        self._update(deviation, (secondary_spread, slope, flow), HEAT_VAR)

        if flow < RETURN_OFFSET_FLOW_RATIO * self.secondary_flow:
            self.return_offset = self._limit(
                self.return_offset + RETURN_OFFSET_WEIGHT * (return_rise - self.return_offset),
                (-RETURN_OFFSET_LIMIT_K, RETURN_OFFSET_LIMIT_K),
            )
        elif return_rise - self.return_offset > RETURN_MIN_RISE_K:
            rise = return_rise - self.return_offset
            through_flow = flow * (secondary_spread - rise)
            self._update(
                through_flow - self.secondary_flow * secondary_spread,
                (secondary_spread, 0.0, 0.0),
                RETURN_VAR,
            )
        self.windows += 1

    def _valve_changed(self, now: datetime, relative: float) -> bool:
        """Hold back outliers; a repeated deviation means the flow really changed."""
        if abs(relative) <= VALVE_DEVIATION:
            self._deviations = []
            return False
        if self._deviations and self._deviations[-1] * relative < 0:
            self._deviations = []
        self._deviations.append(relative)
        if len(self._deviations) >= VALVE_CONFIRM_WINDOWS:
            self._deviations = []
            self.windows = 0
            self.secondary_flow = None
            self._var[0] = [INITIAL_FLOW_VAR, 0.0, 0.0]
            self._var[1][0] = self._var[2][0] = 0.0
            self._last_update = None
            self.disturb(now, REASON_VALVE)
        return True

    @staticmethod
    def _slope_per_minute(samples: list[tuple[datetime, float]]) -> float:
        """Least-squares slope, robust against the 0.1 K resolution of typical sensors."""
        start = samples[0][0]
        times = [(time - start).total_seconds() / 60.0 for time, _ in samples]
        mean_time = sum(times) / len(times)
        mean_value = sum(value for _, value in samples) / len(samples)
        spread = sum((time - mean_time) ** 2 for time in times)
        return sum(
            (time - mean_time) * (value - mean_value) for time, (_, value) in zip(times, samples)
        ) / spread

    def _drift(self, now: datetime) -> None:
        """Slow random drift, so that the learned values can follow real changes."""
        if self._last_update is not None:
            hours = min(24.0, max(0.0, (now - self._last_update).total_seconds() / 3600.0))
            for index, (rate, limit) in enumerate((
                (FLOW_DRIFT_VAR_PER_HOUR, INITIAL_FLOW_VAR),
                (STORAGE_DRIFT_VAR_PER_HOUR, INITIAL_STORAGE_VAR),
                (OFFSET_DRIFT_VAR_PER_HOUR, INITIAL_OFFSET_VAR),
            )):
                self._var[index][index] = min(limit, self._var[index][index] + rate * hours)
        self._last_update = now

    def _update(self, deviation: float, x: tuple[float, float, float], noise: float) -> None:
        """One Kalman step for (Vs, M, b); x holds their coefficients in the balance."""
        var = self._var
        projected = [sum(var[i][j] * x[j] for j in range(3)) for i in range(3)]
        total = noise + sum(x[i] * projected[i] for i in range(3))
        gain = [value / total for value in projected]
        self.secondary_flow = self._limit(
            (self.secondary_flow or 0.0) + gain[0] * deviation, FLOW_LIMITS_L_MIN
        )
        self.storage_volume = self._limit(self.storage_volume + gain[1] * deviation, STORAGE_LIMITS_L)
        self.supply_offset = self._limit(self.supply_offset + gain[2] * deviation, OFFSET_LIMITS_K)
        self._var = [[var[i][j] - gain[i] * projected[j] for j in range(3)] for i in range(3)]

    @staticmethod
    def _limit(value: float, limits: tuple[float, float]) -> float:
        return min(limits[1], max(limits[0], value))

    # --- Persistence -------------------------------------------------------------

    def to_dict(self) -> dict[str, object]:
        return {
            "secondary_flow": self.secondary_flow,
            "storage_volume": self.storage_volume,
            "supply_offset": self.supply_offset,
            "return_offset": self.return_offset,
            "windows": self.windows,
            "variance": [list(row) for row in self._var],
            "speed_per_flow": self._speed_per_flow,
        }

    def from_dict(self, data: dict) -> None:
        """Restore learned values; the estimator still settles first after a restart."""
        self.reset()
        try:
            flow = data["secondary_flow"]
            storage = float(data["storage_volume"])
            supply_offset = float(data["supply_offset"])  # missing before 2026.12.3: relearn
            return_offset = float(data["return_offset"])
            windows = int(data["windows"])
            variance = [[float(value) for value in row] for row in data["variance"]]
            ratio = data.get("speed_per_flow")
            flow = None if flow is None else float(flow)
            ratio = None if ratio is None else float(ratio)
        except (KeyError, TypeError, ValueError):
            return
        if [len(row) for row in variance] != [3, 3, 3]:
            return
        self.secondary_flow, self.storage_volume, self.windows = flow, storage, windows
        self.supply_offset, self.return_offset = supply_offset, return_offset
        self._var, self._speed_per_flow = variance, ratio
