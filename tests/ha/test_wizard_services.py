"""The admin-only actions of nivuus_wizard, inside Home Assistant.

What is proven here and nowhere else: that Home Assistant refuses the actions
to a user who is not an administrator BEFORE anything reaches the agent, that
an administrator's call reaches the agent as the command the agent expects,
and that every refusal comes back as a translated error.
"""
from __future__ import annotations

import logging

import probatio
import pytest

from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
from homeassistant.helpers import translation
from homeassistant.setup import async_setup_component

from custom_components.nivuus_wizard.const import CONF_WS_PORT, CONF_WS_TOKEN, DOMAIN, SERVICES

RULE = {"zone": "home", "kind": "port", "port": "8443", "protocol": "tcp"}
SECRET = " pässwörd 密码 "

# One valid call per action, with the command the agent must receive.
CALLS = {
    "add_firewall_rule": (RULE, "firewall_rule",
                          {"op": "add", "zone": "home", "rule": {"kind": "port", "port": "8443", "protocol": "tcp"}}),
    "remove_firewall_rule": ({"zone": "home", "kind": "service", "service": "ssh"}, "firewall_rule",
                             {"op": "remove", "zone": "home", "rule": {"kind": "service", "service": "ssh"}}),
    "set_interface_zone": ({"interface": "lanBridge", "zone": "home"}, "interface_zone",
                           {"interface": "lanBridge", "zone": "home"}),
    "create_wifi_network": ({"ssid": "客人网络", "password": SECRET, "security": "WPA3-SAE"}, "wifi_create",
                            {"ssid": "客人网络", "password": SECRET, "security": "WPA3-SAE"}),
    "update_wifi_network": ({"ssid": "guests", "new_ssid": "visitors"}, "wifi_update",
                            {"ssid": "guests", "new_ssid": "visitors"}),
    "delete_wifi_network": ({"ssid": "guests"}, "wifi_delete", {"ssid": "guests"}),
    "set_wifi_radio": ({"band": "5", "channel": 44, "width": 80}, "wifi_radio", {"band": "5", "channel": 44, "width": 80}),
    "set_pppoe_credentials": ({"username": "user@isp.example", "password": SECRET}, "pppoe_credentials",
                              {"username": "user@isp.example", "password": SECRET}),
    # Actions on the host: each was an MQTT button or switch any user could press.
    "restart_service": ({"service": "networkmanager"}, "restart_service", {"service": "networkmanager"}),
    "control_vm": ({"vm": "Windows", "command": "stop"}, "vm_command", {"vm": "Windows", "command": "stop"}),
    "reload_wifi": ({}, "wifi_reload", {}),
    "set_guest_vpn": ({"enabled": False}, "guest_vpn", {"enabled": False}),
    "test_ups_battery": ({}, "ups_battery_test", {}),
    # DHCP reservations: the label is omitted, never null, when the caller gives none.
    "reserve_address": ({"mac": "02:00:00:00:00:0a", "ip": "192.168.0.50", "label": "مطبخ"}, "dhcp_reserve",
                        {"mac": "02:00:00:00:00:0a", "ip": "192.168.0.50", "label": "مطبخ"}),
    "release_address": ({"mac": "02:00:00:00:00:0a"}, "dhcp_release", {"mac": "02:00:00:00:00:0a"}),
}


async def call(hass: HomeAssistant, service: str, data: dict, user=None, response: bool = True):
    return await hass.services.async_call(
        DOMAIN, service, data, blocking=True, return_response=response,
        context=Context(user_id=user.id if user else None),
    )


def test_every_action_has_a_case() -> None:
    assert sorted(CALLS) == sorted(SERVICES)


async def test_actions_are_registered_before_any_agent_is_configured(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, DOMAIN, {})
    assert sorted(hass.services.async_services_for_domain(DOMAIN)) == sorted(SERVICES)
    with pytest.raises(ServiceValidationError) as raised:
        await call(hass, "add_firewall_rule", RULE)
    assert raised.value.translation_key == "not_configured"


@pytest.mark.parametrize("service", sorted(CALLS))
async def test_an_administrator_reaches_the_agent(hass, entry, agent, hass_admin_user, service) -> None:
    data, action, params = CALLS[service]
    agent.result = {"ok": True, "echo": service}

    answer = await call(hass, service, data, hass_admin_user)

    assert [(c["type"], c["feature"], c["action"], c["params"]) for c in agent.commands] == [
        ("action", "admin", action, params)
    ]
    assert answer == {"ok": True, "echo": service}


@pytest.mark.parametrize("service", sorted(CALLS))
async def test_a_user_who_is_not_an_administrator_is_refused(hass, entry, agent, hass_read_only_user, service) -> None:
    with pytest.raises(Unauthorized):
        await call(hass, service, CALLS[service][0], hass_read_only_user)
    # Refused by Home Assistant itself: the agent was never contacted.
    assert agent.connections == 0
    assert agent.commands == []


async def test_a_user_in_the_users_group_is_refused(hass, entry, agent) -> None:
    """The ordinary household account: neither read-only nor administrator."""
    # The first user ever created is the owner, whatever its group.
    await hass.auth.async_create_user("Owner", group_ids=["system-admin"])
    user = await hass.auth.async_create_user("Tablet", group_ids=["system-users"])
    assert not user.is_admin
    with pytest.raises(Unauthorized):
        await call(hass, "set_pppoe_credentials", CALLS["set_pppoe_credentials"][0], user)
    assert agent.connections == 0


async def test_a_call_without_user_is_home_assistants_own(hass, entry, agent) -> None:
    """An automation: it comes from the configuration, which only administrators edit."""
    assert await call(hass, "delete_wifi_network", {"ssid": "guests"}, None, response=False) is None
    assert agent.params() == [{"ssid": "guests"}]


async def test_the_websocket_api_refuses_a_user_who_is_not_an_administrator(
    hass, entry, agent, hass_ws_client, hass_read_only_access_token
) -> None:
    """The path the dashboard takes: `call_service` over Home Assistant's WebSocket API."""
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json_auto_id({
        "type": "call_service", "domain": DOMAIN, "service": "add_firewall_rule",
        "service_data": RULE, "return_response": True,
    })
    reply = await client.receive_json()
    assert reply["success"] is False
    assert agent.connections == 0


async def test_the_websocket_api_answers_an_administrator_the_agents_result(
    hass, entry, agent, hass_ws_client
) -> None:
    agent.result = {"ok": True, "op": "add", "zone": "home"}
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({
        "type": "call_service", "domain": DOMAIN, "service": "add_firewall_rule",
        "service_data": RULE, "return_response": True,
    })
    reply = await client.receive_json()
    assert reply["success"] is True
    assert reply["result"]["response"] == {"ok": True, "op": "add", "zone": "home"}


async def test_the_websocket_api_carries_a_refusal_as_a_key_and_placeholders(
    hass, entry, agent, hass_ws_client
) -> None:
    """What the dashboard words: the key and the placeholders, not an English sentence."""
    agent.result = {"ok": False, "failed": "refused", "detail": "interface-uplink", "interface": "wan0"}
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({
        "type": "call_service", "domain": DOMAIN, "service": "add_firewall_rule",
        "service_data": RULE, "return_response": True,
    })
    error = (await client.receive_json())["error"]
    assert error["code"] == "service_validation_error"
    assert error["translation_domain"] == DOMAIN
    assert error["translation_key"] == "refused_interface_uplink"
    assert error["translation_placeholders"] == {"reason": "interface-uplink", "interface": "wan0"}


@pytest.mark.parametrize(("result", "error", "key", "placeholders"), [
    ({"ok": False, "failed": "refused", "detail": "zone-inactive"}, ServiceValidationError,
     "refused_zone_inactive", {"reason": "zone-inactive", "interface": ""}),
    ({"ok": False, "failed": "invalid", "detail": "port"}, ServiceValidationError, "failed_invalid", {"detail": "port"}),
    ({"ok": False, "failed": "exists"}, ServiceValidationError, "failed_exists", {"detail": ""}),
    ({"ok": False, "failed": "runtime", "detail": "Error: ALREADY_ENABLED"}, HomeAssistantError,
     "failed_runtime", {"detail": "Error: ALREADY_ENABLED"}),
    ({"ok": False, "failed": "unavailable", "detail": "hostapd_manager"}, HomeAssistantError,
     "failed_unavailable", {"detail": "hostapd_manager"}),
    ("done", HomeAssistantError, "agent_error", {"reason": "the agent's answer is not a result"}),
])
async def test_a_failed_result_is_a_translated_error(hass, entry, agent, hass_admin_user, result, error, key, placeholders) -> None:
    agent.result = result
    with pytest.raises(HomeAssistantError) as raised:
        await call(hass, "add_firewall_rule", RULE, hass_admin_user)
    # The exact class: a host failure must not pass for a mistake of the caller.
    assert type(raised.value) is error
    assert raised.value.translation_domain == DOMAIN
    assert raised.value.translation_key == key
    assert raised.value.translation_placeholders == placeholders


async def test_an_agent_too_old_for_the_actions_says_so(hass, entry, agent, hass_admin_user) -> None:
    agent.answers[("admin", "firewall_rule")] = Exception("Unknown feature: admin")
    with pytest.raises(HomeAssistantError) as raised:
        await call(hass, "add_firewall_rule", RULE, hass_admin_user)
    assert raised.value.translation_key == "agent_error"
    assert raised.value.translation_placeholders == {"reason": "Unknown feature: admin"}


async def test_a_refused_token_is_reported(hass, entry, agent, hass_admin_user) -> None:
    agent.token = "rotated"
    with pytest.raises(HomeAssistantError) as raised:
        await call(hass, "add_firewall_rule", RULE, hass_admin_user)
    assert raised.value.translation_key == "invalid_auth"
    assert agent.commands == []


async def test_an_unreachable_agent_is_reported(hass, entry, agent, hass_admin_user, unused_tcp_port_factory) -> None:
    hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_WS_PORT: unused_tcp_port_factory()})
    with pytest.raises(HomeAssistantError) as raised:
        await call(hass, "add_firewall_rule", RULE, hass_admin_user)
    assert raised.value.translation_key == "cannot_connect"


@pytest.mark.parametrize(("service", "data"), [
    ("add_firewall_rule", {"kind": "port", "port": "8443", "protocol": "tcp"}),           # no zone
    ("add_firewall_rule", {**RULE, "kind": "rich"}),                                      # unknown kind
    ("add_firewall_rule", {**RULE, "permanent": False}),                                  # unknown field
    ("set_interface_zone", {"interface": ["lanBridge"], "zone": "home"}),                 # not a string
    ("create_wifi_network", {"ssid": "party"}),                                           # no security
    ("update_wifi_network", {"new_ssid": "visitors"}),                                    # no network named
    ("update_wifi_network", {"ssid": "guests", "bands": []}),                             # no band at all
    ("update_wifi_network", {"ssid": "guests", "bands": ["6"]}),                          # a band no radio has
    ("set_wifi_radio", {"band": "5", "channel": 44}),                                     # no width
    ("set_wifi_radio", {"band": "5", "channel": 44, "width": 30}),                        # not a width
    ("set_wifi_radio", {"band": "6", "channel": 1, "width": 20}),                         # not a band
    ("set_pppoe_credentials", {"password": "x"}),                                         # no user name
    ("restart_service", {}),                                                              # no unit
    ("control_vm", {"vm": "Windows", "command": "destroy"}),                              # not a button's command
    ("control_vm", {"command": "start"}),                                                 # no VM
    ("set_guest_vpn", {}),                                                                # no choice
    ("reload_wifi", {"mode": "restart"}),                                                 # takes nothing
    ("reserve_address", {"ip": "192.168.0.50"}),                                          # no MAC
    ("reserve_address", {"mac": "02:00:00:00:00:0a"}),                                    # no address
    ("reserve_address", {"mac": "02:00:00:00:00:0a", "ip": "192.168.0.50", "label": ["x"]}),  # not a string
    ("release_address", {}),                                                              # no MAC
])
async def test_a_malformed_call_never_reaches_the_agent(hass, entry, agent, hass_admin_user, service, data) -> None:
    with pytest.raises(probatio.Invalid):
        await call(hass, service, data, hass_admin_user)
    assert agent.connections == 0


@pytest.mark.parametrize(("service", "data", "result", "error", "key"), [
    ("restart_service", {"service": "sshd"}, {"ok": False, "failed": "unknown-service", "detail": "sshd"},
     ServiceValidationError, "failed_unknown_service"),
    ("control_vm", {"vm": "Windows", "command": "start"},
     {"ok": False, "failed": "virsh", "detail": "domain is already running"}, HomeAssistantError, "failed_virsh"),
    ("set_guest_vpn", {"enabled": True}, {"ok": False, "failed": "switch", "detail": "no_config"},
     HomeAssistantError, "failed_switch"),
    ("test_ups_battery", {}, {"ok": False, "failed": "no-credentials"}, HomeAssistantError, "failed_no_credentials"),
    ("reserve_address", CALLS["reserve_address"][0], {"ok": False, "failed": "address-taken"},
     ServiceValidationError, "failed_address_taken"),
    ("reserve_address", CALLS["reserve_address"][0], {"ok": False, "failed": "invalid", "detail": "mac"},
     ServiceValidationError, "failed_invalid"),
    ("release_address", CALLS["release_address"][0], {"ok": False, "failed": "unknown-reservation"},
     ServiceValidationError, "failed_unknown_reservation"),
    ("reserve_address", CALLS["reserve_address"][0], {"ok": False, "failed": "write", "detail": "EACCES"},
     HomeAssistantError, "failed_write"),
    ("set_wifi_radio", CALLS["set_wifi_radio"][0], {"ok": False, "failed": "band-locked", "detail": "2.4"},
     ServiceValidationError, "failed_band_locked"),
    ("set_wifi_radio", CALLS["set_wifi_radio"][0],
     {"ok": False, "failed": "apply", "detail": "channel 36 at 80 MHz", "rolledBack": True},
     HomeAssistantError, "failed_radio_restored"),
    ("set_wifi_radio", CALLS["set_wifi_radio"][0],
     {"ok": False, "failed": "apply", "detail": "no channel", "rolledBack": False},
     HomeAssistantError, "failed_radio_not_restored"),
    ("update_wifi_network", {"ssid": "guests", "hidden": True}, {"ok": False, "failed": "apply", "detail": "x"},
     HomeAssistantError, "failed_apply"),
])
async def test_a_host_action_that_fails_says_why(hass, entry, agent, hass_admin_user, service, data, result, error, key) -> None:
    agent.result = result
    with pytest.raises(HomeAssistantError) as raised:
        await call(hass, service, data, hass_admin_user)
    assert type(raised.value) is error
    assert raised.value.translation_key == key


async def test_the_guest_vpn_choice_accepts_what_a_toggle_sends(hass, entry, agent, hass_admin_user) -> None:
    """cv.boolean: an automation may write "off"; the agent always receives a boolean."""
    await call(hass, "set_guest_vpn", {"enabled": "off"}, hass_admin_user)
    assert agent.params() == [{"enabled": False}]


async def test_a_reservation_without_a_label_sends_no_label_key(hass, entry, agent, hass_admin_user) -> None:
    """A null label is refused by the agent as malformed; an omitted one clears the label."""
    agent.result = {"ok": True, "mac": "02:00:00:00:00:0a", "ip": "192.168.0.50", "label": "",
                    "moves_at_renewal": False, "signalled": ["localBridge"], "not_running": []}
    answer = await call(hass, "reserve_address", {"mac": "02:00:00:00:00:0a", "ip": "192.168.0.50"}, hass_admin_user)
    assert agent.params() == [{"mac": "02:00:00:00:00:0a", "ip": "192.168.0.50"}]
    assert answer == agent.result


async def test_a_rule_missing_what_its_kind_needs_is_refused_with_the_field(hass, entry, agent, hass_admin_user) -> None:
    with pytest.raises(ServiceValidationError) as raised:
        await call(hass, "add_firewall_rule", {"zone": "home", "kind": "forward", "port": "80", "protocol": "tcp"}, hass_admin_user)
    assert raised.value.translation_key == "missing_field"
    assert raised.value.translation_placeholders == {"field": "to_address"}
    assert agent.connections == 0


async def test_a_passphrase_is_never_logged(hass, entry, agent, hass_admin_user, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    agent.result = {"ok": False, "failed": "invalid", "detail": "password-wpa2"}
    with pytest.raises(ServiceValidationError):
        await call(hass, "create_wifi_network", CALLS["create_wifi_network"][0], hass_admin_user)
    agent.result = {"ok": True}
    await call(hass, "set_pppoe_credentials", CALLS["set_pppoe_credentials"][0], hass_admin_user)
    assert SECRET.strip() not in caplog.text
    assert entry.data[CONF_WS_TOKEN] not in caplog.text


@pytest.mark.parametrize("language", ["en", "fr"])
async def test_every_error_an_action_raises_has_a_sentence(hass, entry, language) -> None:
    """Through Home Assistant's own loader, which is what the frontend reads."""
    from custom_components.nivuus_wizard.actions import exception_keys

    messages = await translation.async_get_translations(hass, language, "exceptions", [DOMAIN])
    for key in (*exception_keys(), "not_configured", "cannot_connect", "invalid_auth", "timeout", "agent_error"):
        assert f"component.{DOMAIN}.exceptions.{key}.message" in messages, key


async def test_every_action_has_a_description_home_assistant_can_load(hass) -> None:
    """services.yaml as Home Assistant reads it, the field-less actions included."""
    from homeassistant.helpers.service import async_get_all_descriptions

    assert await async_setup_component(hass, DOMAIN, {})
    descriptions = (await async_get_all_descriptions(hass))[DOMAIN]
    assert sorted(descriptions) == sorted(SERVICES)
    assert descriptions["reload_wifi"]["fields"] == {}
    assert sorted(descriptions["control_vm"]["fields"]) == ["command", "vm"]
