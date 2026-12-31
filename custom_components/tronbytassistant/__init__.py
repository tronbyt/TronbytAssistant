"""The TronbytAssistant integration."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType
import voluptuous as vol

from .api import TronbytApiClient, normalize_base_url
from .const import CONF_API_URL, CONF_TOKEN, CONF_VERIFY_SSL, DOMAIN
from .coordinator import TronbytConfigEntry, TronbytCoordinator
from .services import async_setup_services

PLATFORMS: list[Platform] = [
    Platform.LIGHT,
    Platform.SWITCH,
    Platform.NUMBER,
    Platform.TIME,
    Platform.SELECT,
    Platform.BUTTON,
    Platform.TEXT,
    Platform.UPDATE,
]

CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                vol.Required(CONF_API_URL): cv.string,
                vol.Required(CONF_TOKEN): cv.string,
                vol.Optional(CONF_VERIFY_SSL, default=True): cv.boolean,
            }
        ),
    },
    extra=vol.ALLOW_EXTRA,
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up domain services and support legacy YAML imports."""
    async_setup_services(hass)

    if DOMAIN not in config:
        return True

    existing_entries = hass.config_entries.async_entries(DOMAIN)
    if existing_entries:
        return True

    hass.async_create_task(
        hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_IMPORT},
            data=config[DOMAIN],
        )
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: TronbytConfigEntry) -> bool:
    """Set up TronbytAssistant from a config entry."""
    try:
        base_url = normalize_base_url(entry.data.get(CONF_API_URL))
    except ValueError as err:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="invalid_url",
        ) from err

    verify_ssl = cv.boolean(entry.data.get(CONF_VERIFY_SSL, True))
    session = async_get_clientsession(hass, verify_ssl=verify_ssl)
    client = TronbytApiClient(session, base_url, str(entry.data[CONF_TOKEN]))
    coordinator = TronbytCoordinator(hass, client, entry)
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: TronbytConfigEntry) -> bool:
    """Unload a TronbytAssistant config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
