"""Constants for the LuvLink integration."""

from __future__ import annotations

DOMAIN = "luvlink"
API_BASE_URL = "https://app.luvlink.com"
SOCKET_IO_URL = "wss://app.luvlink.com/socket.io/?EIO=4&transport=websocket"

CONF_TOKEN = "token"
CONF_USER_ID = "user_id"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_ENABLE_WEBSOCKET = "enable_websocket"

DEFAULT_SCAN_INTERVAL = 30
MIN_SCAN_INTERVAL = 10
MAX_SCAN_INTERVAL = 300
DEFAULT_ENABLE_WEBSOCKET = True

OFFLINE_GRACE_SECONDS = 90
SOCKET_IO_RECEIVE_TIMEOUT = 60.0

DEFAULT_SATURATION = 255
DEFAULT_PATTERN = 1

EVENT_TYPE_GROUP_SIGNAL = "group_signal"
EVENT_TYPE_LAMP_SIGNAL = "lamp_signal"

SERVICE_SEND_GROUP_SIGNAL = "send_group_signal"
SERVICE_SEND_LAMP_SIGNAL = "send_lamp_signal"

ATTR_GROUP_ID = "group_id"
ATTR_LAMP_ID = "lamp_id"
ATTR_COLOR = "color"
ATTR_SATURATION = "saturation"
ATTR_RGB_COLOR = "rgb_color"
ATTR_SECRET_COLOR = "secret_color"
ATTR_DESCRIPTION = "description"
ATTR_PATTERN = "pattern"

MANUFACTURER = "LuvLink"
