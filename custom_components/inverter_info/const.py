"""Constants for the Inverter Info to Apple Home integration."""

DOMAIN = "inverter_info"
PLATFORMS = ["camera"]

# --- power roles -----------------------------------------------------------
# Each role maps to one or more entity_ids; multiple are summed (e.g. two MPPT
# strings -> total PV). `soc` is battery state-of-charge in percent.
# `gen` (generator power) is optional — the generator node only appears when it
# (or one of the gen_* extras) is configured.
ROLE_KEYS = ("pv", "batt", "soc", "grid", "load", "gen")
ROLE_LABELS = {
    "pv": "Solar power (W/kW) — sum of all MPPT strings",
    "batt": "Battery power (W/kW)",
    "soc": "Battery state of charge (%)",
    "grid": "Grid power (W/kW)",
    "load": "Home / load power (W/kW)",
    "gen": "Generator power (W/kW) — optional",
}

# --- optional single-entity extras -----------------------------------------
# Keys match the `ex` dict consumed by render.render(); value = config field.
EXTRA_KEYS = (
    "inv_state",     # inverter operating state (text)
    "inv_fault",     # inverter fault code/text
    "inv_temp",      # inverter temperature (pill on hub)
    "grid_on",       # binary_sensor: grid connected on/off
    "grid_v",        # grid AC voltage (pill on Grid)
    "load_v",        # load/output AC voltage (pill on Home)
    "import_today",  # kWh imported from grid today
    "load_today",    # kWh consumed by home today
    "batt_temp",     # battery temperature (°C)
    "pv_today",      # kWh produced by PV today
    "outage_state",  # normal / planned_outage / emergency
    "outage_off",    # datetime: next planned outage
    "outage_on",     # datetime: next reconnection
    "gen_on",        # binary_sensor: generator connected/running on/off
    "gen_v",         # generator AC voltage (pill on Generator)
    "gen_today",     # kWh produced by the generator today
)
EXTRA_LABELS = {
    "inv_state": "Inverter state (text)",
    "inv_fault": "Inverter fault code/text",
    "inv_temp": "Inverter temperature",
    "grid_on": "Grid connected (binary_sensor on/off)",
    "grid_v": "Grid AC voltage",
    "load_v": "Home/output AC voltage",
    "import_today": "Grid import today (kWh)",
    "load_today": "Home consumption today (kWh)",
    "batt_temp": "Battery temperature (°C)",
    "pv_today": "Solar yield today (kWh)",
    "outage_state": "Outage schedule state (normal/planned_outage/emergency)",
    "outage_off": "Outage schedule: next power-off (datetime)",
    "outage_on": "Outage schedule: next power-on (datetime)",
    "gen_on": "Generator connected/running (binary_sensor on/off)",
    "gen_v": "Generator AC voltage",
    "gen_today": "Generator output today (kWh)",
}

# --- behaviour options -----------------------------------------------------
CONF_NAME = "name"
CONF_INVERT_BATT = "invert_batt"   # after invert: + = discharge
CONF_INVERT_GRID = "invert_grid"   # after invert: + = import
CONF_STALE_SECONDS = "stale_seconds"
CONF_STREAM_FPS = "stream_fps"
CONF_THEME = "theme"               # diagram layout: simple / standard / zones
CONF_LANG = "language"             # on-diagram text language: en / uk
CONF_BG_COLOR = "bg_color"         # canvas background colour (all themes)

DEFAULT_NAME = "Inverter Power Flow"
DEFAULT_STALE_SECONDS = 15
DEFAULT_STREAM_FPS = 2
DEFAULT_BG_COLOR = "#000000"       # black, matching the iOS dark-mode look

# diagram layouts; "standard" keeps existing installs looking identical
THEMES = ("simple", "standard", "zones")
DEFAULT_THEME = "standard"
# on-diagram text languages (also flips the default node labels)
LANGS = ("en", "uk")
DEFAULT_LANG = "en"

# --- editable on-diagram labels -------------------------------------------
# config key -> (render label key, default English text)
LABEL_FIELDS = {
    "label_title": ("title", "Power Flow"),
    "label_pv": ("pv", "Solar"),
    "label_grid": ("grid", "Grid"),
    "label_load": ("load", "Home"),
    "label_batt": ("batt", "Battery"),
    "label_gen": ("gen", "Generator"),
}
