"""Constants for the RCS Online-Bestellsystem integration."""

import logging
from typing import Final

DOMAIN: Final = "rcs_obs"

LOGGER: Final = logging.getLogger(__package__)

# Config entry data keys
CONF_PORTAL_URL: Final = "portal_url"
CONF_MANDANT_ID: Final = "mandant_id"
CONF_API_URL: Final = "api_url"
CONF_CLIENT: Final = "client"
CONF_LOGIN: Final = "login"
CONF_BESTELLER_ID: Final = "besteller_id"

# API
DEFAULT_CLIENT: Final = "web"
DEFAULT_API_URL: Final = "https://proxy.mms-rcs.de"
CONFIG_PATH: Final = "/assets/enviroment.config.json"  # vendor spelling

# Commands (see report §7)
CMD_LOGIN: Final = "kunde/LoginAPI_1_5_1"
CMD_ORDERS: Final = "bestellungen/get"
CMD_MENU: Final = "speiseplan/kundeAPI_1_5"
CMD_ZEITRAUM: Final = "speiseplan/zeitraum"

# A successful response carries an app-level code in this set (see report §3.3)
SUCCESS_CODES: Final = frozenset({7101, 7102})

# Domain errorType returned by /login for bad credentials
ERROR_BAD_CREDENTIALS: Final = "EKundeLoginFalsch"

# Nightly poll window (local time); the exact minute is randomised within it.
POLL_WINDOW_START_HOUR: Final = 1
POLL_WINDOW_END_HOUR: Final = 5

# How far ahead to request menu/order data, bounded further by the orderable window.
QUERY_DAYS_AHEAD: Final = 60
