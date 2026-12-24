"""Constants for the Adaptive Hydraulic Pump Optimizer integration."""
from __future__ import annotations

DOMAIN = "adaptive_hydraulic_optimizer"
PLATFORMS: list[str] = ["sensor", "select", "number", "button"]

# --- Config entry keys: required entity mapping (mirrors ahpo_sim's field mapping) ---
CONF_PRIMARY_FLOW_TEMP = "primary_flow_temp"
CONF_PRIMARY_RETURN_TEMP = "primary_return_temp"
CONF_PRIMARY_FLOW_RATE = "primary_flow_rate"
CONF_ELECTRICAL_POWER_TOTAL = "electrical_power_total"
CONF_COMPRESSOR_FREQUENCY = "compressor_frequency"
CONF_OUTDOOR_TEMP = "outdoor_temp"
CONF_CHARGE_PUMP_SPEED = "charge_pump_speed"  # legacy key — kept for migration only
CONF_CHARGE_PUMP_SPEED_INPUT = "charge_pump_speed_input"   # read-only: measured speed sensor
CONF_CHARGE_PUMP_SPEED_OUTPUT = "charge_pump_speed_output"  # writable: setpoint entity (optional)
CONF_CHARGE_PUMP_SPEED_OUTPUT_HEAT = "charge_pump_speed_output_heat"  # optional per-mode override
CONF_CHARGE_PUMP_SPEED_OUTPUT_COOL = "charge_pump_speed_output_cool"  # optional per-mode override
CONF_CHARGE_PUMP_SPEED_OUTPUT_DHW = "charge_pump_speed_output_dhw"  # optional per-mode override
CONF_SECONDARY_FLOW_TEMP = "secondary_flow_temp"
CONF_SECONDARY_RETURN_TEMP = "secondary_return_temp"

REQUIRED_ENTITY_KEYS = (
    CONF_PRIMARY_FLOW_TEMP,
    CONF_PRIMARY_RETURN_TEMP,
    CONF_PRIMARY_FLOW_RATE,
    CONF_ELECTRICAL_POWER_TOTAL,
    CONF_COMPRESSOR_FREQUENCY,
    CONF_OUTDOOR_TEMP,
    CONF_CHARGE_PUMP_SPEED_INPUT,
    CONF_SECONDARY_FLOW_TEMP,
    CONF_SECONDARY_RETURN_TEMP,
)

# --- Config entry keys: optional entity mapping ---
CONF_OPERATING_MODE = "operating_mode"
CONF_ERROR_STATUS = "error_status"
CONF_DHW_TARGET_TEMP = "dhw_target_temp"
CONF_BLOCKING_ENTITY = "blocking_entity"

OPTIONAL_ENTITY_KEYS = (
    CONF_OPERATING_MODE,
    CONF_ERROR_STATUS,
    CONF_DHW_TARGET_TEMP,
    CONF_BLOCKING_ENTITY,
)

OUTPUT_ENTITY_KEYS = (
    CONF_CHARGE_PUMP_SPEED_OUTPUT,
    CONF_CHARGE_PUMP_SPEED_OUTPUT_HEAT,
    CONF_CHARGE_PUMP_SPEED_OUTPUT_COOL,
    CONF_CHARGE_PUMP_SPEED_OUTPUT_DHW,
)

DEFAULT_EXPORT_DAYS = 14

# --- Options (tunable at runtime via the Options Flow, added in Milestone 2) ---
OPT_CONFIDENCE_THRESHOLD = "confidence_threshold"
OPT_CONFIDENCE_MIN_SAMPLES = "confidence_min_samples"
OPT_CONFIDENCE_MAX_SPREAD_ERROR_STD = "confidence_max_spread_error_std"
OPT_CONFIDENCE_AGE_HALFLIFE_DAYS = "confidence_age_halflife_days"
OPT_SETTLING_TIME_MINUTES = "settling_time_minutes"
OPT_AVERAGING_TIME_MINUTES = "averaging_time_minutes"
OPT_SPREAD_CONTROLLER_KP = "spread_controller_kp"
OPT_SPREAD_CONTROLLER_DEADBAND_K = "spread_controller_deadband_k"
OPT_SPREAD_CONTROLLER_MAX_STEP_PERCENT = "spread_controller_max_step_percent"
OPT_MIN_COMPRESSOR_FREQUENCY_HZ = "min_compressor_frequency_hz"
OPT_MIN_CHARGE_PUMP_SPEED_PERCENT = "min_charge_pump_speed_percent"
OPT_MIN_SPEED_STEP_PERCENT = "min_speed_step_percent"
OPT_DECISION_LOG_ENABLED = "decision_log_enabled"
OPT_DHW_MODE_STATE = "dhw_mode_state"
OPT_DHW_STANDBY_SPEED_PERCENT = "dhw_standby_speed"
OPT_DHW_CONTROL_INTERVAL_S = "dhw_control_interval_s"
OPT_DHW_OFFSET_K = "dhw_offset_k"
OPT_DHW_KP = "dhw_kp"
OPT_DHW_DEADBAND_K = "dhw_deadband_k"
OPT_DHW_KD = "dhw_kd"
OPT_DHW_MAX_STEP_PERCENT = "dhw_max_step_percent"
OPT_FLOW_MARGIN_PERCENT = "flow_margin_percent"
OPT_FLOW_SETTLE_DEFROST_MINUTES = "flow_settle_defrost_minutes"
OPT_FLOW_SETTLE_DHW_MINUTES = "flow_settle_dhw_minutes"
OPT_FLOW_SETTLE_POWER_MINUTES = "flow_settle_power_minutes"
OPT_FLOW_SETTLE_VALVE_MINUTES = "flow_settle_valve_minutes"
OPT_FLOW_POWER_CHANGE_HZ = "flow_power_change_hz"

DEFAULT_OPTIONS: dict[str, float | bool | str] = {
    OPT_CONFIDENCE_THRESHOLD: 0.7,
    OPT_CONFIDENCE_MIN_SAMPLES: 5,
    OPT_CONFIDENCE_MAX_SPREAD_ERROR_STD: 0.5,
    OPT_CONFIDENCE_AGE_HALFLIFE_DAYS: 30.0,
    OPT_SETTLING_TIME_MINUTES: 3.0,
    OPT_AVERAGING_TIME_MINUTES: 5.0,
    OPT_SPREAD_CONTROLLER_KP: 2.0,
    OPT_SPREAD_CONTROLLER_DEADBAND_K: 0.3,
    OPT_SPREAD_CONTROLLER_MAX_STEP_PERCENT: 5.0,
    OPT_MIN_COMPRESSOR_FREQUENCY_HZ: 20.0,
    OPT_MIN_CHARGE_PUMP_SPEED_PERCENT: 15.0,
    OPT_MIN_SPEED_STEP_PERCENT: 0.0,
    OPT_DECISION_LOG_ENABLED: False,
    OPT_DHW_MODE_STATE: "hw",
    OPT_DHW_STANDBY_SPEED_PERCENT: 30.0,
    OPT_DHW_CONTROL_INTERVAL_S: 10.0,
    OPT_DHW_OFFSET_K: 1.0,
    OPT_DHW_KP: 1.0,
    OPT_DHW_KD: 4.0,
    OPT_DHW_DEADBAND_K: 0.5,
    OPT_DHW_MAX_STEP_PERCENT: 2.0,
    OPT_FLOW_MARGIN_PERCENT: 7.0,
    OPT_FLOW_SETTLE_DEFROST_MINUTES: 15.0,
    OPT_FLOW_SETTLE_DHW_MINUTES: 15.0,
    OPT_FLOW_SETTLE_POWER_MINUTES: 5.0,
    OPT_FLOW_SETTLE_VALVE_MINUTES: 10.0,
    OPT_FLOW_POWER_CHANGE_HZ: 3.0,
}

STORAGE_VERSION = 1
STORAGE_KEY = f"{DOMAIN}_characteristic_map"
