"""Nivuus server: the setup wizard and the admin-only actions on the server.

The server's firewall, Wi-Fi networks and PPPoE credentials are changed by the
mqtt system agent (nivuus/mqtt). This integration is Home Assistant's side of
the agent's token-authenticated WebSocket:

- its config flow is a first-run wizard (config_flow.py);
- its actions are the only way Home Assistant changes the firewall, the Wi-Fi
  networks or the PPPoE credentials, and only for administrators (services.py).

The config entry holds how to reach the agent and nothing else.
"""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .services import async_setup_services

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions once, whether or not an agent is configured yet."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return True
