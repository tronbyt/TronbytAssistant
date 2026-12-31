"""Constants for the TronbytAssistant integration."""

from __future__ import annotations

DOMAIN = "tronbytassistant"

CONF_TOKEN = "token"
CONF_API_URL = "apiurl"
CONF_VERIFY_SSL = "verify_ssl"

ATTR_CONTENT = "content"
ATTR_DEVICE_NAME = "devicename"
ATTR_DEVICENANME = ATTR_DEVICE_NAME  # Backwards-compatible alias
ATTR_DEVICE_IDS = "device_ids"
ATTR_CONT_TYPE = "contenttype"
ATTR_CUSTOM_CONT = "customcontent"
ATTR_CONTENT_ID = "contentid"
ATTR_TEXT_TYPE = "texttype"
ATTR_FONT = "font"
ATTR_COLOR = "color"
ATTR_TITLE_CONTENT = "titlecontent"
ATTR_TITLE_COLOR = "titlecolor"
ATTR_TITLE_FONT = "titlefont"
ATTR_BACKGROUND_COLOR = "background_color"
ATTR_EMOJI = "emoji"
ATTR_ARGS = "arguments"
ATTR_PUBLISH_TYPE = "publishtype"
ATTR_COALESCE_ID = "coalesce_id"

DEFAULT_POLL_INTERVAL = 30
REQUEST_TIMEOUT = 15
MAX_CONCURRENT_REQUESTS = 5
MAX_ERROR_TEXT_LENGTH = 512
