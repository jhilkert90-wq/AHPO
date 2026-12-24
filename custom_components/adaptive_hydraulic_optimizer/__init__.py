"""Adaptive Hydraulic Pump Optimizer: async_setup_entry/async_unload_entry."""
from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.event import async_track_time_interval

from .const import (
    CONF_CHARGE_PUMP_SPEED,
    CONF_CHARGE_PUMP_SPEED_INPUT,
    DEFAULT_EXPORT_DAYS,
    DEFAULT_OPTIONS,
    DOMAIN,
    OPT_AVERAGING_TIME_MINUTES,
    OPT_SPREAD_CONTROLLER_KP,
    OPT_SPREAD_CONTROLLER_DEADBAND_K,
    OPT_SPREAD_CONTROLLER_MAX_STEP_PERCENT,
    OPT_CONFIDENCE_AGE_HALFLIFE_DAYS,
    OPT_CONFIDENCE_MAX_SPREAD_ERROR_STD,
    OPT_CONFIDENCE_MIN_SAMPLES,
    OPT_CONFIDENCE_THRESHOLD,
    OPT_DECISION_LOG_ENABLED,
    OPT_DHW_CONTROL_INTERVAL_S,
    OPT_DHW_DEADBAND_K,
    OPT_DHW_KD,
    OPT_DHW_KP,
    OPT_DHW_MAX_STEP_PERCENT,
    OPT_DHW_MODE_STATE,
    OPT_DHW_OFFSET_K,
    OPT_DHW_STANDBY_SPEED_PERCENT,
    OPT_FLOW_MARGIN_PERCENT,
    OPT_FLOW_SETTLE_DEFROST_MINUTES,
    OPT_FLOW_SETTLE_DHW_MINUTES,
    OPT_FLOW_SETTLE_POWER_MINUTES,
    OPT_FLOW_SETTLE_VALVE_MINUTES,
    OPT_FLOW_POWER_CHANGE_HZ,
    OPT_MIN_CHARGE_PUMP_SPEED_PERCENT,
    OPT_MIN_COMPRESSOR_FREQUENCY_HZ,
    OPT_MIN_SPEED_STEP_PERCENT,
    OPT_SETTLING_TIME_MINUTES,
    PLATFORMS,
    REQUIRED_ENTITY_KEYS,
    STORAGE_KEY,
)
from .coordinator import AhpoCoordinator
from .core.flow_balance import FlowBalanceEstimator, FlowBalanceSettings
from .core.hw_strategy import DhwController
from .core.characteristic_map import CharacteristicMap
from .core.phase_manager import PhaseManager
from .decision_log import DecisionLogger
from .export import async_register_view
from .learning import LearningEngine
from .services import async_register_services, async_unregister_services
from .storage import CharacteristicMapStore

_LOGGER = logging.getLogger(__name__)

SAVE_INTERVAL = timedelta(minutes=5)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up one configured heat pump: load the characteristic map, start the coordinator."""
    # Prefer options over original data so edits via the Options Flow take effect.
    entity_map = {**entry.data, **entry.options}

    # Migrate legacy charge_pump_speed key to charge_pump_speed_input so existing
    # config entries created before the input/output split continue to work.
    if CONF_CHARGE_PUMP_SPEED in entity_map and CONF_CHARGE_PUMP_SPEED_INPUT not in entity_map:
        entity_map[CONF_CHARGE_PUMP_SPEED_INPUT] = entity_map[CONF_CHARGE_PUMP_SPEED]

    _async_validate_entities(hass, entry, entity_map)

    # Resolve all tunable options, falling back to hardcoded defaults.
    opts = {**DEFAULT_OPTIONS, **entry.options}

    cool_map = CharacteristicMap()
    heat_map = CharacteristicMap()
    store = CharacteristicMapStore(hass, entry.entry_id)
    flow_balance = FlowBalanceEstimator(
        FlowBalanceSettings(
            margin_percent=float(opts[OPT_FLOW_MARGIN_PERCENT]),
            settle_defrost_minutes=float(opts[OPT_FLOW_SETTLE_DEFROST_MINUTES]),
            settle_dhw_minutes=float(opts[OPT_FLOW_SETTLE_DHW_MINUTES]),
            settle_power_minutes=float(opts[OPT_FLOW_SETTLE_POWER_MINUTES]),
            settle_valve_minutes=float(opts[OPT_FLOW_SETTLE_VALVE_MINUTES]),
            power_change_hz=float(opts[OPT_FLOW_POWER_CHANGE_HZ]),
            min_speed_percent=float(opts[OPT_MIN_CHARGE_PUMP_SPEED_PERCENT]),
        )
    )
    await store.async_load(cool_map, heat_map, flow_balance)

    storage_path = f".storage/{STORAGE_KEY}_{entry.entry_id}"
    _LOGGER.info("AHPO characteristic map stored at: %s", storage_path)

    # Optionally create the decision logger (enabled via config option).
    decision_logger: DecisionLogger | None = None
    if opts.get(OPT_DECISION_LOG_ENABLED):
        decision_logger = DecisionLogger(hass, entry.entry_id)
        _LOGGER.info(
            "AHPO decision log enabled at: .storage/adaptive_hydraulic_optimizer_decisions_%s.jsonl",
            entry.entry_id,
        )

    phase_manager = PhaseManager(
        # Pass heat_map as the backing map for PhaseManager.active_cell_fraction().
        # Sensors and diagnostics compute the fraction across both maps directly,
        # so heat_map here only serves as the fallback for any direct calls to
        # phase_manager.active_cell_fraction().
        heat_map,
        confidence_threshold=float(opts[OPT_CONFIDENCE_THRESHOLD]),
        min_samples=int(opts[OPT_CONFIDENCE_MIN_SAMPLES]),
        max_spread_error_std=float(opts[OPT_CONFIDENCE_MAX_SPREAD_ERROR_STD]),
        age_halflife_days=float(opts[OPT_CONFIDENCE_AGE_HALFLIFE_DAYS]),
    )

    learning_engine = LearningEngine(
        cool_map=cool_map,
        heat_map=heat_map,
        phase_manager=phase_manager,
        min_charge_pump_speed=float(opts[OPT_MIN_CHARGE_PUMP_SPEED_PERCENT]),
        spread_controller_kp=float(opts[OPT_SPREAD_CONTROLLER_KP]),
        spread_controller_deadband_k=float(opts[OPT_SPREAD_CONTROLLER_DEADBAND_K]),
        spread_controller_max_step_percent=float(opts[OPT_SPREAD_CONTROLLER_MAX_STEP_PERCENT]),
    )

    coordinator = AhpoCoordinator(
        hass,
        entity_map,
        learning_engine,
        phase_manager,
        min_compressor_frequency=float(opts[OPT_MIN_COMPRESSOR_FREQUENCY_HZ]),
        min_charge_pump_speed=float(opts[OPT_MIN_CHARGE_PUMP_SPEED_PERCENT]),
        min_speed_step_percent=float(opts[OPT_MIN_SPEED_STEP_PERCENT]),
        settling_time_minutes=float(opts[OPT_SETTLING_TIME_MINUTES]),
        averaging_time_minutes=float(opts[OPT_AVERAGING_TIME_MINUTES]),
        decision_logger=decision_logger,
        dhw_mode_state=str(opts[OPT_DHW_MODE_STATE]),
        dhw_standby_speed=float(opts[OPT_DHW_STANDBY_SPEED_PERCENT]),
        dhw_control_interval_s=float(opts[OPT_DHW_CONTROL_INTERVAL_S]),
        dhw_controller=DhwController(
            offset_k=float(opts[OPT_DHW_OFFSET_K]),
            kp=float(opts[OPT_DHW_KP]),
            kd=float(opts[OPT_DHW_KD]),
            deadband_k=float(opts[OPT_DHW_DEADBAND_K]),
            max_step_percent=float(opts[OPT_DHW_MAX_STEP_PERCENT]),
            min_speed=float(opts[OPT_MIN_CHARGE_PUMP_SPEED_PERCENT]),
        ),
        flow_balance=flow_balance,
    )
    coordinator.async_start()

    async def _async_save(_event_or_time) -> None:
        await store.async_save(cool_map, heat_map, flow_balance)

    unsubscribe_save = async_track_time_interval(hass, _async_save, SAVE_INTERVAL)
    # A restart does not unload entries, so save the newest values on shutdown as well.
    entry.async_on_unload(hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, _async_save))

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {
        "cool_map": cool_map,
        "heat_map": heat_map,
        "phase_manager": phase_manager,
        "learning_engine": learning_engine,
        "coordinator": coordinator,
        "store": store,
        "unsubscribe_save": unsubscribe_save,
        "export_days": DEFAULT_EXPORT_DAYS,
    }

    # Register services idempotently — safe to call on every setup.
    async_register_services(hass)
    async_register_view(hass)

    # Reload the entry automatically when the user saves new options.
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the config entry when options are updated."""
    await hass.config_entries.async_reload(entry.entry_id)


def _async_validate_entities(hass: HomeAssistant, entry: ConfigEntry, entity_map: dict) -> None:
    """Fail fast (with an automatic HA retry) instead of silently running with missing entities."""
    missing = [
        key
        for key in REQUIRED_ENTITY_KEYS
        if hass.states.get(entity_map.get(key, "")) is None
    ]
    if missing:
        raise ConfigEntryNotReady(f"Mapped entities not yet available: {missing}")


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Stop the coordinator, persist one last time, and tear down."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if not unload_ok:
        return False

    data = hass.data[DOMAIN].pop(entry.entry_id)
    data["coordinator"].async_stop()
    data["unsubscribe_save"]()
    await data["store"].async_save(data["cool_map"], data["heat_map"], data["coordinator"].flow_balance)

    if not hass.data[DOMAIN]:
        async_unregister_services(hass)

    return True


