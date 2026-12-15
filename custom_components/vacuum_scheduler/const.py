"""Constants for Vacuum Scheduler."""

DOMAIN = "vacuum_scheduler"
STORAGE_VERSION = 1
STORAGE_KEY = "vacuum_scheduler_data"

CONF_VACUUM_ENTITY = "vacuum_entity"
CONF_PROFILE_ENTITY = "profile_entity"  # e.g. input_boolean.semester_lage
CONF_ROOMS_RAW = "rooms_raw"  # textarea: "segment_id,name" per line
CONF_PRESENCE_ENTITY = "presence_entity"  # zone/person/device_tracker - drives triggering
CONF_AWAY_DELAY_MINUTES = "away_delay_minutes"
CONF_HOLD_ENTITIES = "hold_entities"  # helpers that stop all passes while on, e.g. guests
CONF_STOP_WHEN_HOME = "stop_when_home"
CONF_NOTIFY_ENTITIES = "notify_entities"  # notify.* that get our notices, besides HA itself
CONF_NOTICE_IMAGE = "notice_image"  # "map", "none", or a URL / /local/ path
NOTICE_IMAGE_MAP = "map"
NOTICE_IMAGE_NONE = "none"
CONF_SEMESTER_INTERVAL_DAYS = "semester_interval_days"
CONF_CLEAN_MODE_ENTITY = "clean_mode_entity"  # Roborock's "Cleaning mode" select
CONF_MOP_INTENSITY_ENTITY = "mop_intensity_entity"  # Roborock's "Mop intensity" select

DEFAULT_PROFILES = ["normal", "semester"]
DEFAULT_AWAY_DELAY_MINUTES = 10
DEFAULT_SEMESTER_INTERVAL_DAYS = 1
DEFAULT_STOP_WHEN_HOME = True
DEFAULT_RESTART_AFTER_DAYS = 3  # no cleaning for this long: start passes over instead of continuing
PAUSED_ROOM_REMINDER_DAYS = 3

EVENT_SCHEDULE_UPDATED = "vacuum_scheduler_schedule_updated"

# Segment clean repeat count and vacuum/mop mode, per row.
CLEAN_MODES = ("vacuum", "mop", "vacuum_mop")
# Our modes -> what the "Cleaning mode" select calls them, depending on model.
CLEAN_MODE_OPTIONS = {
    "vacuum": ("vacuum",),
    "mop": ("mop",),
    "vacuum_mop": ("vac_and_mop", "vacuum_and_mop"),
}
DEFAULT_CLEAN_MODE = "vacuum"
MIN_CYCLES = 1
MAX_CYCLES = 3
DEFAULT_CYCLES = 1

# Following a segment clean through the vacuum's reported state.
CYCLE_START_GRACE_SECONDS = 120  # command sent -> 'cleaning'
CYCLE_COMPLETE_TIMEOUT_SECONDS = 4 * 60 * 60
CYCLE_SETTLE_SECONDS = 5 * 60  # docked this long = done, not a mop wash/bin emptying
PAUSED_GIVE_UP_SECONDS = 15 * 60
# With a full battery a job is done as soon as the robot is back charging, once the
# bin has been emptied; it's in the dock this long either way.
QUICK_SETTLE_SECONDS = 45
# Back in the dock with less than this, it may only have come back to charge halfway.
CHARGED_ENOUGH = 30
CHARGE_TIMEOUT_SECONDS = 4 * 60 * 60  # gives up waiting for the battery after this

# Battery, in percent. Above START_NOW the next job goes straight away; below
# CHARGE_BELOW the robot charges up to CHARGE_UNTIL first. 0 turns each off.
DEFAULT_SETTINGS = {"start_now_above": 80, "charge_below": 25, "charge_until": 35}
# What the status sensor says when the robot is just sitting in the dock.
CHARGING_STATES = ("charging", "charging_complete", "idle")

RETRY_SECONDS = 5 * 60  # vacuum busy/unavailable when a pass should start
DAILY_CHECK_HOUR = 10  # vacation passes on days nobody leaves home, and reminders

# Sidebar panel: serves www/ straight from the integration, no manual
# copy-to-config/www or Lovelace resource registration needed.
PANEL_URL_PATH = "vacuum-scheduler"
PANEL_TITLE = "Vacuum Scheduler"
PANEL_ICON = "mdi:robot-vacuum-variant"
STATIC_URL_BASE = "/vacuum_scheduler_frontend"
CARD_FILENAME = "vacuum-scheduler-card.js"
CARD_ELEMENT_NAME = "vacuum-scheduler-card"

# Sending the robot home right after stopping it can fail: tries, and seconds between.
DOCK_ATTEMPTS = 4
DOCK_RETRY_SECONDS = 10
