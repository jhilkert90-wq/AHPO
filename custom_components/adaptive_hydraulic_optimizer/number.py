"""Number platform: live-adjustable confidence threshold and P-controller parameters."""
from __future__ import annotations

from homeassistant.components.number import RestoreNumber
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DEFAULT_EXPORT_DAYS, DOMAIN
from .coordinator import AhpoCoordinator
from .core.phase_manager import PhaseManager
from .entity_base import ahpo_device_info
from .learning import LearningEngine


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    data = hass.data[DOMAIN][entry.entry_id]
    phase_manager: PhaseManager = data["phase_manager"]
    learning_engine: LearningEngine = data["learning_engine"]
    coordinator: AhpoCoordinator = data["coordinator"]
    async_add_entities([
        AhpoDhwStandbySpeedNumber(coordinator, entry),
        AhpoDhwControlIntervalNumber(coordinator, entry),
        AhpoConfidenceThresholdNumber(phase_manager, entry),
        AhpoSpreadControllerKpNumber(learning_engine, entry),
        AhpoSpreadControllerDeadbandNumber(learning_engine, entry),
        AhpoExportDaysNumber(data, entry),
    ])


class _AhpoRestorableNumber(RestoreNumber):
    """Base class that restores the last known numeric value after a HA restart."""

    _attr_should_poll = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last_data = await self.async_get_last_number_data()
        if last_data is not None and last_data.native_value is not None:
            value = float(last_data.native_value)
            if self._attr_native_min_value <= value <= self._attr_native_max_value:
                await self.async_set_native_value(value)


class AhpoConfidenceThresholdNumber(_AhpoRestorableNumber):
    """Confidence score a cell must reach before it is released for Phase B."""

    _attr_has_entity_name = True
    _attr_name = "Confidence threshold"
    _attr_icon = "mdi:gauge"
    _attr_native_min_value = 0.0
    _attr_native_max_value = 1.0
    _attr_native_step = 0.05

    def __init__(self, phase_manager: PhaseManager, entry: ConfigEntry) -> None:
        self._phase_manager = phase_manager
        self._attr_unique_id = f"{entry.entry_id}_confidence_threshold"
        self._attr_native_value = phase_manager.confidence_threshold
        self._attr_device_info = ahpo_device_info(entry)

    async def async_set_native_value(self, value: float) -> None:
        self._phase_manager.confidence_threshold = value
        self._attr_native_value = value
        self.async_write_ha_state()


class AhpoSpreadControllerKpNumber(_AhpoRestorableNumber):
    """Proportional gain Kp (%/K) of the spread-error P-controller — tunable live."""

    _attr_has_entity_name = True
    _attr_name = "Kp (aktiv)"
    _attr_icon = "mdi:knob"
    _attr_native_min_value = 0.1
    _attr_native_max_value = 20.0
    _attr_native_step = 0.1
    _attr_native_unit_of_measurement = "%/K"

    def __init__(self, learning_engine: LearningEngine, entry: ConfigEntry) -> None:
        self._learning_engine = learning_engine
        self._attr_unique_id = f"{entry.entry_id}_spread_controller_kp"
        self._attr_native_value = learning_engine.spread_controller_kp
        self._attr_device_info = ahpo_device_info(entry)

    async def async_set_native_value(self, value: float) -> None:
        self._learning_engine.spread_controller_kp = value
        self._attr_native_value = value
        self.async_write_ha_state()


class AhpoSpreadControllerDeadbandNumber(_AhpoRestorableNumber):
    """Deadband (K) of the spread-error P-controller — tunable live."""

    _attr_has_entity_name = True
    _attr_name = "Totzone (Deadband)"
    _attr_icon = "mdi:minus-circle-outline"
    _attr_native_min_value = 0.0
    _attr_native_max_value = 5.0
    _attr_native_step = 0.05
    _attr_native_unit_of_measurement = "K"

    def __init__(self, learning_engine: LearningEngine, entry: ConfigEntry) -> None:
        self._learning_engine = learning_engine
        self._attr_unique_id = f"{entry.entry_id}_spread_controller_deadband_k"
        self._attr_native_value = learning_engine.spread_controller_deadband_k
        self._attr_device_info = ahpo_device_info(entry)

    async def async_set_native_value(self, value: float) -> None:
        self._learning_engine.spread_controller_deadband_k = value
        self._attr_native_value = value
        self.async_write_ha_state()


class AhpoDhwStandbySpeedNumber(_AhpoRestorableNumber):
    """Charge pump speed (%) used in hot-water mode while the compressor is stopped."""

    _attr_has_entity_name = True
    _attr_name = "HW standby speed"
    _attr_icon = "mdi:pump"
    _attr_native_min_value = 0.0
    _attr_native_max_value = 100.0
    _attr_native_step = 1.0
    _attr_native_unit_of_measurement = "%"

    def __init__(self, coordinator: AhpoCoordinator, entry: ConfigEntry) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry.entry_id}_dhw_standby_speed"
        self._attr_native_value = coordinator.dhw_standby_speed
        self._attr_device_info = ahpo_device_info(entry)

    async def async_set_native_value(self, value: float) -> None:
        self._coordinator.dhw_standby_speed = value
        self._attr_native_value = value
        self.async_write_ha_state()


class AhpoDhwControlIntervalNumber(_AhpoRestorableNumber):
    """Control interval (s) of the hot-water strategy, independent of heat/cool."""

    _attr_has_entity_name = True
    _attr_name = "HW control interval"
    _attr_icon = "mdi:timer-outline"
    _attr_native_min_value = 1.0
    _attr_native_max_value = 60.0
    _attr_native_step = 1.0
    _attr_native_unit_of_measurement = "s"

    def __init__(self, coordinator: AhpoCoordinator, entry: ConfigEntry) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{entry.entry_id}_dhw_control_interval_s"
        self._attr_native_value = coordinator.dhw_control_interval_s
        self._attr_device_info = ahpo_device_info(entry)

    async def async_set_native_value(self, value: float) -> None:
        self._coordinator.dhw_control_interval_s = value
        self._attr_native_value = value
        self.async_write_ha_state()


class AhpoExportDaysNumber(_AhpoRestorableNumber):
    """How many days of history the data export contains."""

    _attr_has_entity_name = True
    _attr_name = "Export-Zeitraum"
    _attr_icon = "mdi:calendar-range"
    _attr_native_min_value = 1.0
    _attr_native_max_value = 365.0
    _attr_native_step = 1.0
    _attr_native_unit_of_measurement = "d"

    def __init__(self, entry_data: dict, entry: ConfigEntry) -> None:
        self._entry_data = entry_data
        self._attr_unique_id = f"{entry.entry_id}_export_days"
        self._attr_native_value = float(DEFAULT_EXPORT_DAYS)
        self._attr_device_info = ahpo_device_info(entry)

    async def async_set_native_value(self, value: float) -> None:
        self._entry_data["export_days"] = int(value)
        self._attr_native_value = value
        self.async_write_ha_state()
