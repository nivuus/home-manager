"""The wizard: it proves the connection, forwards what is typed, and stores only the connection."""
from __future__ import annotations

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.nivuus_wizard.const import CONF_WS_HOST, CONF_WS_PORT, CONF_WS_TOKEN, DOMAIN

from .conftest import TOKEN

SECRET = " pässwörd 密码 "


def connection(agent, token: str = TOKEN) -> dict:
    return {CONF_WS_HOST: "127.0.0.1", CONF_WS_PORT: agent.port, CONF_WS_TOKEN: token}


async def start(hass: HomeAssistant, agent, token: str = TOKEN):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
    return await hass.config_entries.flow.async_configure(result["flow_id"], connection(agent, token))


async def test_the_form_proposes_this_machine(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    defaults = {str(key): key.default() for key in result["data_schema"].schema if hasattr(key, "default") and callable(key.default)}
    assert defaults[CONF_WS_HOST] == "127.0.0.1"


async def test_a_wrong_token_is_refused_on_the_first_form(hass: HomeAssistant, agent) -> None:
    result = await start(hass, agent, "wrong")
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
    assert result["errors"] == {"base": "invalid_auth"}


async def test_an_unreachable_agent_is_refused_on_the_first_form(hass: HomeAssistant, agent, unused_tcp_port_factory) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_WS_HOST: "127.0.0.1", CONF_WS_PORT: unused_tcp_port_factory(), CONF_WS_TOKEN: TOKEN})
    assert result["errors"] == {"base": "cannot_connect"}


async def test_skipping_everything_stores_the_connection_only(hass: HomeAssistant, agent) -> None:
    agent.answers[("network", "get_interfaces")] = [{"name": "lan0"}, {"name": "wan0"}]
    agent.answers[("firewall", "list_zones")] = ["home", "public"]
    result = await start(hass, agent)
    assert result["step_id"] == "network"
    assert result["description_placeholders"] == {"interfaces": "2"}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "skip_wifi": True, "skip_pppoe": True, "skip_firewall": True, "skip_vm": True})
    assert result["step_id"] == "summary"
    assert set(result["description_placeholders"].values()) == {"–"}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == connection(agent)
    assert [c["type"] for c in agent.commands if c["type"] == "action"] == []


async def test_the_steps_forward_what_is_typed_and_keep_none_of_it(hass: HomeAssistant, agent) -> None:
    agent.answers[("firewall", "list_zones")] = ["home", "public"]
    agent.answers[("wifi", "get_networks")] = [{"ssid": "home"}]
    agent.answers[("wifi", "add_network")] = {"success": True}
    agent.answers[("pppoe", "set_credentials")] = {"success": True}
    agent.answers[("firewall", "add_port")] = {"success": True}
    agent.answers[("vm", "list_vms")] = []

    result = await start(hass, agent)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "wifi"
    assert result["description_placeholders"]["existing_count"] == "1"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "wifi_ssid": "客人网络", "wifi_password": SECRET, "wifi_security": "WPA3-SAE", "wifi_band": "5GHz"})
    assert result["step_id"] == "pppoe"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "pppoe_username": "user@isp.example", "pppoe_password": SECRET})
    assert result["step_id"] == "firewall"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "firewall_zone": "home", "firewall_ports": "8443, 9000"})
    # No virtual machine: the step is passed over.
    assert result["step_id"] == "summary"
    assert result["description_placeholders"] == {
        "wifi_configured": "✓", "pppoe_configured": "✓", "firewall_configured": "✓", "vm_configured": "✓"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})

    actions = [(c["feature"], c["action"], c["params"]) for c in agent.commands if c["type"] == "action"]
    assert actions == [
        ("wifi", "add_network", {"ssid": "客人网络", "password": SECRET, "security": "WPA3-SAE", "band": "5GHz"}),
        ("pppoe", "set_credentials", {"username": "user@isp.example", "password": SECRET}),
        ("firewall", "add_port", {"port": "8443", "zone": "home"}),
        ("firewall", "add_port", {"port": "9000", "zone": "home"}),
    ]
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == connection(agent)
    assert SECRET not in str(result["data"]) + str(result.get("options"))


async def test_a_refused_step_shows_the_agents_reason_and_stays(hass: HomeAssistant, agent) -> None:
    agent.answers[("firewall", "list_zones")] = ["external"]
    agent.answers[("firewall", "add_port")] = Exception("Refused (interface-uplink, wan0)")
    result = await start(hass, agent)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "skip_wifi": True, "skip_pppoe": True, "skip_vm": True})
    assert result["step_id"] == "firewall"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "firewall_zone": "external", "firewall_ports": "8443"})
    assert result["step_id"] == "firewall"
    assert result["errors"] == {"base": "firewall_error"}
    assert result["description_placeholders"] == {"reason": "Refused (interface-uplink, wan0)", "port": "8443"}


async def test_reconfiguring_changes_the_connection(hass: HomeAssistant, agent, entry) -> None:
    agent.token = "rotated-token"
    result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], connection(agent, TOKEN))
    assert result["errors"] == {"base": "invalid_auth"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], connection(agent, "rotated-token"))
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_WS_TOKEN] == "rotated-token"
