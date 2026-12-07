"""Constants for Vacuum Scheduler."""

DOMAIN = "vacuum_scheduler"
STORAGE_VERSION = 1
STORAGE_KEY = "vacuum_scheduler_data"

CONF_VACUUM_ENTITY = "vacuum_entity"
CONF_PROFILE_ENTITY = "profile_entity"  # e.g. input_boolean.semester_lage
CONF_ROOMS_RAW = "rooms_raw"  # textarea: "segment_id,name" per line
CONF_PRESENCE_ENTITY = "presence_entity"  # zone/person/device_tracker - drives triggering
CONF_AWAY_DELAY_MINUTES = "away_delay_minutes"

DEFAULT_PROFILES = ["normal", "semester"]
DEFAULT_AWAY_DELAY_MINUTES = 10

EVENT_SCHEDULE_UPDATED = "vacuum_scheduler_schedule_updated"

# Segment clean repeat count and vacuum/mop mode, per row.
CLEAN_MODES = ("vacuum", "mop", "vacuum_mop")
DEFAULT_CLEAN_MODE = "vacuum"
MIN_CYCLES = 1
MAX_CYCLES = 3
DEFAULT_CYCLES = 1

# Between repeat app_segment_clean cycles: how long to wait for the vacuum to
# report it has actually started, and then finished, before firing the next one.
CYCLE_START_GRACE_SECONDS = 30
CYCLE_COMPLETE_TIMEOUT_SECONDS = 90 * 60

# Sidebar panel: serves www/ straight from the integration, no manual
# copy-to-config/www or Lovelace resource registration needed.
PANEL_URL_PATH = "vacuum-scheduler"
PANEL_TITLE = "Vacuum Scheduler"
PANEL_ICON = "mdi:robot-vacuum-variant"
STATIC_URL_BASE = "/vacuum_scheduler_frontend"
CARD_FILENAME = "vacuum-scheduler-card.js"
CARD_ELEMENT_NAME = "vacuum-scheduler-card"
