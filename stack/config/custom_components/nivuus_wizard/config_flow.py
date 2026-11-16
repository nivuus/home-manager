"""Config flow of the Nivuus server integration: a first-run wizard.

The first step stores how to reach the agent (host, port, token) and proves it.
The next ones are optional and each sends one request to the agent: a Wi-Fi
network, the PPPoE credentials, ports to open, virtual machines to start. What
is typed there is forwarded and never stored: the config entry holds the
connection and nothing else, so no passphrase lands in `.storage`, backups or
diagnostics.

Config flows are admin-only in Home Assistant, which is the access control the
wizard relies on. The agent applies its own rules to every request (it refuses,
for instance, to open a port on a zone that is not proven local).

Reconfiguring the entry changes the connection, nothing else.
"""
from __future__ import annotations

import logging
from typing import Any

import probatio

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .client import AgentTimeout, CannotConnect, async_send_command
from .const import (
    CONF_FIREWALL_PORTS,
    CONF_FIREWALL_ZONE,
    CONF_PPPOE_PASSWORD,
    CONF_PPPOE_USERNAME,
    CONF_SKIP_FIREWALL,
    CONF_SKIP_PPPOE,
    CONF_SKIP_VM,
    CONF_SKIP_WIFI,
    CONF_VM_AUTOSTART,
    CONF_WIFI_BAND,
    CONF_WIFI_PASSWORD,
    CONF_WIFI_SECURITY,
    CONF_WIFI_SSID,
    CONF_WS_HOST,
    CONF_WS_PORT,
    CONF_WS_TOKEN,
    DEFAULT_WIFI_BAND,
    DEFAULT_WIFI_SECURITY,
    DEFAULT_WS_HOST,
    DEFAULT_WS_PORT,
    DOMAIN,
    ERROR_AGENT,
    ERROR_CANNOT_CONNECT,
    ERROR_FIREWALL,
    ERROR_INVALID_AUTH,
    ERROR_PPPOE,
    ERROR_TIMEOUT,
    ERROR_WIFI,
    FIREWALL_TIMEOUT,
    NAME,
    PPPOE_TIMEOUT,
    QUERY_TIMEOUT,
    VM_TIMEOUT,
    WIFI_BAND_OPTIONS,
    WIFI_SECURITY_OPTIONS,
    WIFI_TIMEOUT,
)
from .protocol import AgentError, AuthRejected, command

_LOGGER = logging.getLogger(__name__)

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))

# The order of the optional steps, each with the box that skips it.
STEPS = (
    ("wifi", CONF_SKIP_WIFI),
    ("pppoe", CONF_SKIP_PPPOE),
    ("firewall", CONF_SKIP_FIREWALL),
    ("vm", CONF_SKIP_VM),
)

# Shown in the summary; symbols, so the summary reads the same in every language.
DONE = "✓"
SKIPPED = "–"


def _connection_schema(defaults: dict[str, Any]) -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Required(CONF_WS_HOST, default=defaults.get(CONF_WS_HOST, DEFAULT_WS_HOST)): str,
            probatio.Required(CONF_WS_PORT, default=defaults.get(CONF_WS_PORT, DEFAULT_WS_PORT)): cv.port,
            probatio.Required(CONF_WS_TOKEN): PASSWORD_SELECTOR,
        }
    )


_AGENT_FAILURES = (CannotConnect, AuthRejected, AgentTimeout, AgentError)


def _failure_key(err: Exception, refused: str) -> str:
    """The form error for a failed request: ``refused`` when the agent said no, else why it was not reached."""
    if isinstance(err, CannotConnect):
        return ERROR_CANNOT_CONNECT
    if isinstance(err, AuthRejected):
        return ERROR_INVALID_AUTH
    if isinstance(err, AgentTimeout):
        return ERROR_TIMEOUT
    return refused


def _reason(err: Exception) -> str:
    """The agent's own words when it refused; empty otherwise (the error key says it)."""
    return err.reason if isinstance(err, AgentError) else ""


class NivuusWizardConfigFlow(ConfigFlow, domain=DOMAIN):
    """The wizard, and the reconfiguration of the connection."""

    VERSION = 1

    def __init__(self) -> None:
        self._agent: dict[str, Any] = {}
        self._skipped: dict[str, bool] = {}
        self._zones: list[str] = []

    async def _send(self, kind: str, feature: str, action: str, params: dict[str, Any] | None = None,
                    timeout: float = QUERY_TIMEOUT) -> Any:
        """One command to the agent of this flow. Never logged: params carry passphrases."""
        agent = self._agent
        return await async_send_command(
            self.hass, agent[CONF_WS_HOST], agent[CONF_WS_PORT], agent[CONF_WS_TOKEN],
            command(kind, feature, action, params), timeout,
        )

    async def _read(self, feature: str, action: str, fallback: Any) -> Any:
        """A read that only decorates a form: its failure is logged, and the form still shows."""
        try:
            return await self._send("query", feature, action)
        except _AGENT_FAILURES as err:
            _LOGGER.warning("The agent did not answer %s.%s: %s", feature, action, type(err).__name__)
            return fallback

    async def _connection_error(self, user_input: dict[str, Any]) -> tuple[str | None, dict[str, str]]:
        """Why this connection does not work, as (error key, placeholders); (None, {}) when it does."""
        self._agent = {key: user_input[key] for key in (CONF_WS_HOST, CONF_WS_PORT, CONF_WS_TOKEN)}
        try:
            await self._send("query", "wizard", "get_state")
        except _AGENT_FAILURES as err:
            return _failure_key(err, ERROR_AGENT), {"reason": _reason(err)}
        return None, {"reason": ""}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """How to reach the agent."""
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {"reason": ""}
        if user_input is not None:
            error, placeholders = await self._connection_error(user_input)
            if error is None:
                return await self.async_step_network()
            errors["base"] = error
        return self.async_show_form(
            step_id="user", data_schema=_connection_schema(user_input or {}),
            errors=errors, description_placeholders=placeholders,
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Change the host, the port or the token of an existing entry."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {"reason": ""}
        if user_input is not None:
            error, placeholders = await self._connection_error(user_input)
            if error is None:
                return self.async_update_reload_and_abort(entry, data_updates=self._agent)
            errors["base"] = error
        return self.async_show_form(
            step_id="reconfigure", data_schema=_connection_schema(user_input or dict(entry.data)),
            errors=errors, description_placeholders=placeholders,
        )

    async def _next_step(self, after: str | None) -> ConfigFlowResult:
        """The first optional step after ``after`` that was not skipped, else the summary."""
        names = [name for name, _ in STEPS]
        start = names.index(after) + 1 if after else 0
        for name in names[start:]:
            if not self._skipped.get(name):
                return await getattr(self, f"async_step_{name}")()
        return await self.async_step_summary()

    async def async_step_network(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Which optional steps to go through."""
        if user_input is not None:
            self._skipped = {name: bool(user_input.get(box)) for name, box in STEPS}
            return await self._next_step(None)

        interfaces = await self._read("network", "get_interfaces", [])
        zones = await self._read("firewall", "list_zones", [])
        self._zones = [zone for zone in zones if isinstance(zone, str)] if isinstance(zones, list) else []
        return self.async_show_form(
            step_id="network",
            data_schema=probatio.Schema({probatio.Optional(box, default=False): bool for _, box in STEPS}),
            description_placeholders={"interfaces": str(len(interfaces) if isinstance(interfaces, list) else 0)},
        )

    async def async_step_wifi(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Add one Wi-Fi network."""
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {"reason": ""}
        if user_input is not None:
            if user_input.get(CONF_WIFI_SSID):
                try:
                    await self._send("action", "wifi", "add_network", {
                        "ssid": user_input[CONF_WIFI_SSID],
                        "password": user_input.get(CONF_WIFI_PASSWORD, ""),
                        "security": user_input[CONF_WIFI_SECURITY],
                        "band": user_input[CONF_WIFI_BAND],
                    }, WIFI_TIMEOUT)
                except _AGENT_FAILURES as err:
                    errors["base"] = _failure_key(err, ERROR_WIFI)
                    placeholders["reason"] = _reason(err)
            if not errors:
                return await self._next_step("wifi")

        networks = await self._read("wifi", "get_networks", [])
        placeholders["existing_count"] = str(len(networks) if isinstance(networks, list) else 0)
        select = lambda options: SelectSelector(SelectSelectorConfig(options=list(options)))  # noqa: E731
        return self.async_show_form(
            step_id="wifi",
            data_schema=probatio.Schema(
                {
                    probatio.Optional(CONF_WIFI_SSID): str,
                    probatio.Optional(CONF_WIFI_PASSWORD): PASSWORD_SELECTOR,
                    probatio.Required(CONF_WIFI_SECURITY, default=DEFAULT_WIFI_SECURITY): select(WIFI_SECURITY_OPTIONS),
                    probatio.Required(CONF_WIFI_BAND, default=DEFAULT_WIFI_BAND): select(WIFI_BAND_OPTIONS),
                }
            ),
            errors=errors, description_placeholders=placeholders,
        )

    async def async_step_pppoe(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Set the ISP's PPPoE credentials."""
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {"reason": ""}
        if user_input is not None:
            if user_input.get(CONF_PPPOE_USERNAME) and user_input.get(CONF_PPPOE_PASSWORD):
                try:
                    await self._send("action", "pppoe", "set_credentials", {
                        "username": user_input[CONF_PPPOE_USERNAME],
                        "password": user_input[CONF_PPPOE_PASSWORD],
                    }, PPPOE_TIMEOUT)
                except _AGENT_FAILURES as err:
                    errors["base"] = _failure_key(err, ERROR_PPPOE)
                    placeholders["reason"] = _reason(err)
            if not errors:
                return await self._next_step("pppoe")
        return self.async_show_form(
            step_id="pppoe",
            data_schema=probatio.Schema(
                {
                    probatio.Optional(CONF_PPPOE_USERNAME): str,
                    probatio.Optional(CONF_PPPOE_PASSWORD): PASSWORD_SELECTOR,
                }
            ),
            errors=errors, description_placeholders=placeholders,
        )

    async def async_step_firewall(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Open TCP ports in one zone."""
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {"reason": "", "port": ""}
        if user_input is not None:
            zone = user_input.get(CONF_FIREWALL_ZONE)
            ports = [port.strip() for port in str(user_input.get(CONF_FIREWALL_PORTS, "")).split(",") if port.strip()]
            for port in ports if zone else []:
                try:
                    await self._send("action", "firewall", "add_port", {"port": port, "zone": zone}, FIREWALL_TIMEOUT)
                except _AGENT_FAILURES as err:
                    errors["base"] = _failure_key(err, ERROR_FIREWALL)
                    placeholders |= {"reason": _reason(err), "port": port}
                    break
            if not errors:
                return await self._next_step("firewall")

        fields: dict[Any, Any] = {probatio.Optional(CONF_FIREWALL_PORTS): str}
        if self._zones:
            zone_field = probatio.Optional(CONF_FIREWALL_ZONE)
            fields = {zone_field: SelectSelector(SelectSelectorConfig(options=self._zones)), **fields}
        else:
            # The agent did not list its zones: the owner types one, the agent checks it.
            fields = {probatio.Optional(CONF_FIREWALL_ZONE): str, **fields}
        return self.async_show_form(
            step_id="firewall", data_schema=probatio.Schema(fields),
            errors=errors, description_placeholders=placeholders,
        )

    async def async_step_vm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Start virtual machines."""
        if user_input is not None:
            for name in user_input.get(CONF_VM_AUTOSTART, []):
                try:
                    await self._send("action", "vm", "start_vm", {"vmName": name}, VM_TIMEOUT)
                except _AGENT_FAILURES as err:
                    _LOGGER.error("Starting the virtual machine %s failed: %s", name, _reason(err) or type(err).__name__)
            return await self._next_step("vm")

        machines = await self._read("vm", "list_vms", [])
        names = [vm["name"] for vm in machines if isinstance(vm, dict) and isinstance(vm.get("name"), str)] \
            if isinstance(machines, list) else []
        if not names:
            return await self._next_step("vm")
        return self.async_show_form(
            step_id="vm",
            data_schema=probatio.Schema(
                {probatio.Optional(CONF_VM_AUTOSTART): SelectSelector(SelectSelectorConfig(options=names, multiple=True))}
            ),
            description_placeholders={"vm_count": str(len(names))},
        )

    async def async_step_summary(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Create the entry: the connection, nothing that was typed in the steps."""
        if user_input is not None:
            return self.async_create_entry(title=NAME, data=self._agent)
        mark = lambda name: SKIPPED if self._skipped.get(name, True) else DONE  # noqa: E731
        return self.async_show_form(
            step_id="summary",
            data_schema=probatio.Schema({}),
            description_placeholders={f"{name}_configured": mark(name) for name, _ in STEPS},
        )
