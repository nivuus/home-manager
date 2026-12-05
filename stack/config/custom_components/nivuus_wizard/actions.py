"""The admin actions, between Home Assistant's service data and the agent.

Each action is one command of the agent's `admin` feature
(src/features/admin/adminWebSocketHandlers.ts in nivuus/mqtt), which runs the
very code the agent's MQTT commands run. The agent answers a structured result:
`{"ok": true, ...}`, or `{"ok": false, "failed": <code>, "detail": ...}` when it
refuses or fails. This module builds the commands and turns a failed result
into the translation key and placeholders of the error to raise.

Home Assistant validates the shape (services.py); every rule about what a
value may be -- an SSID counted in bytes, a passphrase a WPA2 client can use,
a zone proven local -- is the agent's, and is not repeated here.

No Home Assistant import, on purpose: `make test` checks this with python3
alone. Nothing here logs: the data carries passphrases.
"""
from __future__ import annotations

from typing import Any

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
    DHCP_TIMEOUT,
    FIREWALL_TIMEOUT,
    GUEST_VPN_TIMEOUT,
    PPPOE_TIMEOUT,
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
    SERVICE_TIMEOUT,
    SERVICE_SET_WIFI_RADIO,
    SERVICE_UPDATE_WIFI_NETWORK,
    UPS_TIMEOUT,
    VM_TIMEOUT,
    WIFI_TIMEOUT,
    RADIO_TIMEOUT,
)
from .protocol import ProtocolError, command

FEATURE = "admin"

# What each kind of firewall rule needs, as (service field, agent key).
RULE_FIELDS: dict[str, tuple[tuple[str, str], ...]] = {
    "service": ((ATTR_SERVICE, "service"),),
    "port": ((ATTR_PORT, "port"), (ATTR_PROTOCOL, "protocol")),
    "forward": (
        (ATTR_PORT, "port"),
        (ATTR_PROTOCOL, "protocol"),
        (ATTR_TO_ADDRESS, "toaddr"),
        (ATTR_TO_PORT, "toport"),
    ),
}

# The actions on the host, each one agent action whose params are copied from
# the call's data: (agent action, how long to wait, (service field, agent key)...).
HOST_ACTIONS: dict[str, tuple[str, float, tuple[tuple[str, str], ...]]] = {
    SERVICE_RESTART_SERVICE: ("restart_service", SERVICE_TIMEOUT, ((ATTR_SERVICE, "service"),)),
    SERVICE_CONTROL_VM: ("vm_command", VM_TIMEOUT, ((ATTR_VM, "vm"), (ATTR_COMMAND, "command"))),
    SERVICE_RELOAD_WIFI: ("wifi_reload", WIFI_TIMEOUT, ()),
    SERVICE_SET_GUEST_VPN: ("guest_vpn", GUEST_VPN_TIMEOUT, ((ATTR_ENABLED, "enabled"),)),
    SERVICE_TEST_UPS_BATTERY: ("ups_battery_test", UPS_TIMEOUT, ()),
}

# The agent's failure codes that the caller can fix by changing the request;
# every other one is a failure of the host.
REQUEST_FAILURES = frozenset(
    {
        "invalid",
        "refused",
        "unknown-network",
        "exists",
        "unknown-bridge",
        "primary",
        "band-locked",
        "no-change",
        "unknown-service",
        "not-connected",
        "guest-network",
        "wrong-network",
        "reserved-address",
        "address-taken",
        "address-leased",
        "legacy",
        "pending-restart",
        "unknown-reservation",
        "bridge-down",
    }
)

# Every failure code the agent's admin actions answer (firewallRules.ts,
# firewallChanges.ts, wifiChanges.ts, PppoeCredentials.ts, adminWebSocketHandlers.ts,
# and for the host actions SystemdServices.ts, VmManager.ts, HostapdManager.ts,
# guestVpnSupervisor.ts, UpsMonitor.ts, and for the DHCP reservations
# dhcpReservations.ts).
FAILURES = (
    "invalid",
    "refused",
    "permanent",
    "runtime",
    "unavailable",
    "unknown-network",
    "exists",
    "unknown-bridge",
    "no-config",
    "primary",
    "band-locked",
    "no-change",
    "write",
    "apply",
    "save",
    "unknown-service",
    "restart",
    "virsh",
    "reload",
    "switch-save",
    "switch",
    "no-credentials",
    "unsupported",
    "upscmd",
    "not-connected",
    "guest-network",
    "wrong-network",
    "reserved-address",
    "address-taken",
    "address-leased",
    "legacy",
    "pending-restart",
    "unknown-reservation",
    "bridge-down",
)

# Why the agent refuses to open a zone or move an interface (localZones.ts).
REFUSAL_REASONS = (
    "zone-inactive",
    "interface-unknown",
    "interface-uplink",
    "interface-public",
    "interface-unaddressed",
    "network-unreadable",
)

KEY_MISSING_FIELD = "missing_field"
KEY_FAILED_OTHER = "failed_other"
KEY_REFUSED_OTHER = "refused_other"
# A radio change hostapd never reached (radioChange.ts): the previous settings are back, or not.
KEY_RADIO_RESTORED = "failed_radio_restored"
KEY_RADIO_NOT_RESTORED = "failed_radio_not_restored"


class MissingField(ValueError):
    """A field this kind of request needs is absent; ``field`` names it."""

    def __init__(self, field_name: str) -> None:
        super().__init__(field_name)
        self.field = field_name


class AgentFailure(Exception):
    """A failed result, as the translated error to raise for it."""

    def __init__(self, translation_key: str, placeholders: dict[str, str], request_fault: bool) -> None:
        super().__init__(translation_key)
        self.translation_key = translation_key
        self.placeholders = placeholders
        # True when the request itself is at fault, false when the host failed.
        self.request_fault = request_fault


def failure_key(code: str) -> str:
    return f"failed_{code.replace('-', '_')}"


def refusal_key(reason: str) -> str:
    return f"refused_{reason.replace('-', '_')}"


def exception_keys() -> tuple[str, ...]:
    """Every translation key an action can raise from an agent result or a request."""
    return (
        KEY_MISSING_FIELD,
        KEY_FAILED_OTHER,
        KEY_REFUSED_OTHER,
        KEY_RADIO_RESTORED,
        KEY_RADIO_NOT_RESTORED,
        *(failure_key(code) for code in FAILURES if code != "refused"),
        *(refusal_key(reason) for reason in REFUSAL_REASONS),
    )


def _rule(data: dict[str, Any]) -> dict[str, str]:
    kind = data[ATTR_KIND]
    rule = {"kind": kind}
    for service_field, agent_key in RULE_FIELDS[kind]:
        if service_field not in data:
            raise MissingField(service_field)
        rule[agent_key] = data[service_field]
    return rule


def _optional(data: dict[str, Any], pairs: tuple[tuple[str, str], ...]) -> dict[str, Any]:
    return {agent_key: data[service_field] for service_field, agent_key in pairs if service_field in data}


def build_command(service: str, data: dict[str, Any]) -> tuple[dict[str, Any], float]:
    """The agent command for ``service`` called with ``data``, and how long to wait for it.

    Values go as given, in any script: nothing is trimmed, lowered or re-encoded.
    An optional field left out of the call is left out of the command, which is
    how the agent reads "do not change it".
    """
    if service in (SERVICE_ADD_FIREWALL_RULE, SERVICE_REMOVE_FIREWALL_RULE):
        op = "add" if service == SERVICE_ADD_FIREWALL_RULE else "remove"
        params: dict[str, Any] = {"op": op, "zone": data[ATTR_ZONE], "rule": _rule(data)}
        return command("action", FEATURE, "firewall_rule", params), FIREWALL_TIMEOUT
    if service == SERVICE_SET_INTERFACE_ZONE:
        params = {"interface": data[ATTR_INTERFACE], "zone": data[ATTR_ZONE]}
        return command("action", FEATURE, "interface_zone", params), FIREWALL_TIMEOUT
    if service == SERVICE_CREATE_WIFI_NETWORK:
        params = {"ssid": data[ATTR_SSID], "security": data[ATTR_SECURITY]}
        params |= _optional(data, ((ATTR_PASSWORD, "password"), (ATTR_BRIDGE, "bridge")))
        return command("action", FEATURE, "wifi_create", params), WIFI_TIMEOUT
    if service == SERVICE_UPDATE_WIFI_NETWORK:
        params = {"ssid": data[ATTR_SSID]}
        params |= _optional(
            data,
            (
                (ATTR_NEW_SSID, "new_ssid"),
                (ATTR_PASSWORD, "password"),
                (ATTR_SECURITY, "security"),
                (ATTR_HIDDEN, "hidden"),
                (ATTR_ISOLATED, "isolated"),
                (ATTR_BANDS, "bands"),
            ),
        )
        return command("action", FEATURE, "wifi_update", params), WIFI_TIMEOUT
    if service == SERVICE_SET_WIFI_RADIO:
        params = {"band": data[ATTR_BAND], "channel": data[ATTR_CHANNEL], "width": data[ATTR_WIDTH]}
        return command("action", FEATURE, "wifi_radio", params), RADIO_TIMEOUT
    if service == SERVICE_DELETE_WIFI_NETWORK:
        return command("action", FEATURE, "wifi_delete", {"ssid": data[ATTR_SSID]}), WIFI_TIMEOUT
    if service in HOST_ACTIONS:
        action, timeout, fields = HOST_ACTIONS[service]
        params = {agent_key: data[service_field] for service_field, agent_key in fields}
        return command("action", FEATURE, action, params), timeout
    if service == SERVICE_SET_PPPOE_CREDENTIALS:
        params = {"username": data[ATTR_USERNAME]} | _optional(data, ((ATTR_PASSWORD, "password"),))
        return command("action", FEATURE, "pppoe_credentials", params), PPPOE_TIMEOUT
    if service == SERVICE_RESERVE_ADDRESS:
        # No label key when none was given: the agent refuses a null as malformed,
        # and reads an omitted label as an empty one.
        params = {"mac": data[ATTR_MAC], "ip": data[ATTR_IP]} | _optional(data, ((ATTR_LABEL, "label"),))
        return command("action", FEATURE, "dhcp_reserve", params), DHCP_TIMEOUT
    if service == SERVICE_RELEASE_ADDRESS:
        return command("action", FEATURE, "dhcp_release", {"mac": data[ATTR_MAC]}), DHCP_TIMEOUT
    raise ValueError(f"unknown action {service}")


def check_result(result: Any) -> dict[str, Any]:
    """The agent's result when it succeeded; AgentFailure when it did not.

    The placeholders are the agent's own codes and the host's own messages
    (firewalld, systemd, NetworkManager), never a value the caller sent.
    """
    if not isinstance(result, dict) or not isinstance(result.get("ok"), bool):
        raise ProtocolError("the agent's answer is not a result")
    if result["ok"]:
        return result
    code = str(result.get("failed") or "")
    detail = str(result.get("detail") or "")
    interface = str(result.get("interface") or "")
    request_fault = code in REQUEST_FAILURES
    if code == "refused":
        key = refusal_key(detail) if detail in REFUSAL_REASONS else KEY_REFUSED_OTHER
        raise AgentFailure(key, {"reason": detail, "interface": interface}, request_fault)
    if code == "apply" and isinstance(result.get("rolledBack"), bool):
        key = KEY_RADIO_RESTORED if result["rolledBack"] else KEY_RADIO_NOT_RESTORED
        raise AgentFailure(key, {"detail": detail}, request_fault)
    if code in FAILURES:
        raise AgentFailure(failure_key(code), {"detail": detail}, request_fault)
    raise AgentFailure(KEY_FAILED_OTHER, {"code": code, "detail": detail}, request_fault)
