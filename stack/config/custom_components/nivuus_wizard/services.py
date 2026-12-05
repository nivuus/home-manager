"""Admin-only actions on the server: firewall, Wi-Fi, PPPoE, and the host itself.

Why they exist. The agent also takes these changes as MQTT commands, but Home
Assistant reaches the broker as ONE client: whatever a Home Assistant user can
publish, every Home Assistant user can, and neither the broker nor the agent can
tell an administrator from anyone else. Here Home Assistant itself checks the
caller (`async_register_admin_service`: a call made by a user who is not an
administrator is refused before the handler runs; a call with no user, such as
an automation, comes from Home Assistant's own configuration, which only
administrators edit), then reaches the agent over its token-authenticated
WebSocket. The broker stops accepting those commands from Home Assistant's MQTT
account (hooks/mqtt_accounts.py).

An action answers the agent's structured result when asked for a response. A
refusal or a failure is raised as a translated error (strings.json, exceptions):
ServiceValidationError when the request is at fault, HomeAssistantError when
the host is.

The actions on the host (restart a service, power a VM, reload hostapd,
switch the guest VPN, test the UPS battery) were MQTT buttons and a switch that
any Home Assistant user could press; they follow the same path. The fixed DHCP
addresses (reserve_address, release_address) have no MQTT topic at all: the
dashboard card calls them. The update
entities are not among them: Home Assistant already registers update.install as
admin-only, so the agent's MQTT update entities keep their native card.

Nothing here logs the call's data: it carries passphrases.
"""
from __future__ import annotations

from typing import Any

import probatio

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service

from .actions import KEY_MISSING_FIELD, AgentFailure, MissingField, build_command, check_result
from .client import AgentTimeout, CannotConnect, async_send_command
from .const import (
    ATTR_BAND,
    ATTR_BANDS,
    ATTR_BRIDGE,
    ATTR_CHANNEL,
    ATTR_HIDDEN,
    ATTR_ISOLATED,
    ATTR_COMMAND,
    ATTR_ENABLED,
    ATTR_INTERFACE,
    ATTR_IP,
    ATTR_LABEL,
    ATTR_MAC,
    ATTR_KIND,
    ATTR_NEW_SSID,
    ATTR_PASSWORD,
    ATTR_PORT,
    ATTR_PROTOCOL,
    ATTR_SECURITY,
    ATTR_SERVICE,
    ATTR_SSID,
    ATTR_TO_ADDRESS,
    ATTR_TO_PORT,
    ATTR_USERNAME,
    ATTR_WIDTH,
    ATTR_VM,
    ATTR_ZONE,
    CONF_WS_HOST,
    CONF_WS_PORT,
    CONF_WS_TOKEN,
    DOMAIN,
    ERROR_AGENT,
    ERROR_CANNOT_CONNECT,
    ERROR_INVALID_AUTH,
    ERROR_TIMEOUT,
    RULE_KINDS,
    SERVICE_ADD_FIREWALL_RULE,
    SERVICE_CONTROL_VM,
    SERVICE_CREATE_WIFI_NETWORK,
    SERVICE_DELETE_WIFI_NETWORK,
    SERVICE_RELEASE_ADDRESS,
    SERVICE_RELOAD_WIFI,
    SERVICE_REMOVE_FIREWALL_RULE,
    SERVICE_RESERVE_ADDRESS,
    SERVICE_RESTART_SERVICE,
    SERVICE_SET_GUEST_VPN,
    SERVICE_SET_INTERFACE_ZONE,
    SERVICE_SET_PPPOE_CREDENTIALS,
    SERVICE_TEST_UPS_BATTERY,
    SERVICE_SET_WIFI_RADIO,
    SERVICE_UPDATE_WIFI_NETWORK,
    WIFI_BANDS,
    VM_COMMANDS,
)
from .protocol import AgentError, AuthRejected

KEY_NOT_CONFIGURED = "not_configured"

# The shape only. What a value may be is the agent's to decide (actions.py): a
# rule written here as well would be a second rule, free to drift from the first.
# Ports are strings because a rule may name a range ("8000-8100").
_FIREWALL_RULE = probatio.Schema(
    {
        probatio.Required(ATTR_ZONE): cv.string,
        probatio.Required(ATTR_KIND): probatio.In(RULE_KINDS),
        probatio.Optional(ATTR_SERVICE): cv.string,
        probatio.Optional(ATTR_PORT): cv.string,
        probatio.Optional(ATTR_PROTOCOL): cv.string,
        probatio.Optional(ATTR_TO_ADDRESS): cv.string,
        probatio.Optional(ATTR_TO_PORT): cv.string,
    }
)

SCHEMAS: dict[str, probatio.Schema] = {
    SERVICE_ADD_FIREWALL_RULE: _FIREWALL_RULE,
    SERVICE_REMOVE_FIREWALL_RULE: _FIREWALL_RULE,
    SERVICE_SET_INTERFACE_ZONE: probatio.Schema(
        {probatio.Required(ATTR_INTERFACE): cv.string, probatio.Required(ATTR_ZONE): cv.string}
    ),
    SERVICE_CREATE_WIFI_NETWORK: probatio.Schema(
        {
            probatio.Required(ATTR_SSID): cv.string,
            probatio.Required(ATTR_SECURITY): cv.string,
            probatio.Optional(ATTR_PASSWORD): cv.string,
            probatio.Optional(ATTR_BRIDGE): cv.string,
        }
    ),
    SERVICE_UPDATE_WIFI_NETWORK: probatio.Schema(
        {
            probatio.Required(ATTR_SSID): cv.string,
            probatio.Optional(ATTR_NEW_SSID): cv.string,
            probatio.Optional(ATTR_PASSWORD): cv.string,
            probatio.Optional(ATTR_SECURITY): cv.string,
            probatio.Optional(ATTR_HIDDEN): cv.boolean,
            probatio.Optional(ATTR_ISOLATED): cv.boolean,
            probatio.Optional(ATTR_BANDS): probatio.All(
                cv.ensure_list, [probatio.In(WIFI_BANDS)], probatio.Length(min=1)
            ),
        }
    ),
    SERVICE_SET_WIFI_RADIO: probatio.Schema(
        {
            probatio.Required(ATTR_BAND): probatio.In(WIFI_BANDS),
            probatio.Required(ATTR_CHANNEL): cv.positive_int,
            probatio.Required(ATTR_WIDTH): probatio.All(probatio.Coerce(int), probatio.In((20, 40, 80, 160))),
        }
    ),
    SERVICE_DELETE_WIFI_NETWORK: probatio.Schema({probatio.Required(ATTR_SSID): cv.string}),
    SERVICE_SET_PPPOE_CREDENTIALS: probatio.Schema(
        {probatio.Required(ATTR_USERNAME): cv.string, probatio.Optional(ATTR_PASSWORD): cv.string}
    ),
    # The unit's id as the agent's topics name it (networkmanager); the agent
    # accepts only the units it watches.
    SERVICE_RESTART_SERVICE: probatio.Schema({probatio.Required(ATTR_SERVICE): cv.string}),
    SERVICE_CONTROL_VM: probatio.Schema(
        {probatio.Required(ATTR_VM): cv.string, probatio.Required(ATTR_COMMAND): probatio.In(VM_COMMANDS)}
    ),
    SERVICE_RELOAD_WIFI: probatio.Schema({}),
    SERVICE_SET_GUEST_VPN: probatio.Schema({probatio.Required(ATTR_ENABLED): cv.boolean}),
    SERVICE_TEST_UPS_BATTERY: probatio.Schema({}),
    # Strings only: a MAC in any notation, an address, a label in any script. The
    # agent normalises the MAC and judges the address and the label.
    SERVICE_RESERVE_ADDRESS: probatio.Schema(
        {
            probatio.Required(ATTR_MAC): cv.string,
            probatio.Required(ATTR_IP): cv.string,
            probatio.Optional(ATTR_LABEL): cv.string,
        }
    ),
    SERVICE_RELEASE_ADDRESS: probatio.Schema({probatio.Required(ATTR_MAC): cv.string}),
}


def _error(cls: type[HomeAssistantError], key: str, placeholders: dict[str, str] | None = None) -> HomeAssistantError:
    return cls(translation_domain=DOMAIN, translation_key=key, translation_placeholders=placeholders)


async def _async_handle(call: ServiceCall) -> ServiceResponse:
    """Send the action to the agent and answer its result."""
    hass = call.hass
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise _error(ServiceValidationError, KEY_NOT_CONFIGURED)
    agent = entries[0].data
    try:
        command, timeout = build_command(call.service, dict(call.data))
    except MissingField as err:
        raise _error(ServiceValidationError, KEY_MISSING_FIELD, {"field": err.field}) from err

    try:
        data: Any = await async_send_command(
            hass, agent[CONF_WS_HOST], agent[CONF_WS_PORT], agent[CONF_WS_TOKEN], command, timeout
        )
        result = check_result(data)
    except CannotConnect as err:
        raise _error(HomeAssistantError, ERROR_CANNOT_CONNECT) from err
    except AuthRejected as err:
        raise _error(HomeAssistantError, ERROR_INVALID_AUTH) from err
    except AgentTimeout as err:
        raise _error(HomeAssistantError, ERROR_TIMEOUT) from err
    except AgentError as err:
        # Its own words: an agent too old for these actions says so here.
        raise _error(HomeAssistantError, ERROR_AGENT, {"reason": err.reason}) from err
    except AgentFailure as err:
        cls = ServiceValidationError if err.request_fault else HomeAssistantError
        raise _error(cls, err.translation_key, err.placeholders) from err
    return result if call.return_response else None


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register the admin-only actions."""
    for service, schema in SCHEMAS.items():
        async_register_admin_service(
            hass, DOMAIN, service, _async_handle, schema=schema, supports_response=SupportsResponse.OPTIONAL
        )
