#!/usr/bin/env python3
"""Do the admin actions of nivuus_wizard still say what the agent understands?

The integration turns a Home Assistant action into one command of the agent's
`admin` feature (nivuus/mqtt, src/features/admin/adminWebSocketHandlers.ts) and
the agent's structured result into a translated error. Nothing in Home
Assistant checks either mapping: a drift shows up as a firewall rule the agent
calls invalid, or as a raw key where a person expected a sentence. Hence these
assertions, run without Home Assistant installed. The actions themselves
(admin check, schema, transport) are under tests/ha/, which needs it.

Run: python3 tests/test_wizard_actions.py
"""
import importlib
import json
import pathlib
import sys
import types
import uuid

# Do not seed a __pycache__ in the deployed subtree: install.py copies it as is
# to the target, and Home Assistant would load the stale cache.
sys.dont_write_bytecode = True

REPO = pathlib.Path(__file__).resolve().parents[1]
COMPONENTS = REPO / "stack" / "config" / "custom_components"
INTEGRATION = COMPONENTS / "nivuus_wizard"
sys.path.insert(0, str(REPO / "tests"))

# The package's __init__ imports Home Assistant; its pure modules do not. They
# are loaded through an empty package of the same name, so their relative
# imports resolve without running __init__.
package = types.ModuleType("nivuus_wizard")
package.__path__ = [str(INTEGRATION)]
sys.modules["nivuus_wizard"] = package
const = importlib.import_module("nivuus_wizard.const")
protocol = importlib.import_module("nivuus_wizard.protocol")
actions = importlib.import_module("nivuus_wizard.actions")

sys.path.insert(0, str(COMPONENTS / "nivuus_vpn"))
import payloads as vpn_payloads  # noqa: E402
from translation_parity import check_translations, placeholders  # noqa: E402

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


def raises(label, exc_type, fn, *args):
    try:
        fn(*args)
    except exc_type as err:
        return err
    except Exception as err:  # noqa: BLE001 -- the wrong type IS the failure
        failures.append(f"{label}: raised {type(err).__name__}: {err}")
        return None
    failures.append(f"{label}: did not raise {exc_type.__name__}")
    return None


def built(service, data):
    command, timeout = actions.build_command(service, data)
    uuid.UUID(command["id"])
    check(f"{service} is an action of the admin feature",
          (command["type"], command["feature"]), ("action", "admin"))
    return command["action"], command["params"], timeout


# --- firewall rules: the JSON the agent's rule/set topic takes ----------------
check("a service rule",
      built(const.SERVICE_ADD_FIREWALL_RULE, {"zone": "home", "kind": "service", "service": "https"}),
      ("firewall_rule", {"op": "add", "zone": "home", "rule": {"kind": "service", "service": "https"}},
       const.FIREWALL_TIMEOUT))
check("a port rule, removed",
      built(const.SERVICE_REMOVE_FIREWALL_RULE,
            {"zone": "home", "kind": "port", "port": "8000-8100", "protocol": "udp"})[:2],
      ("firewall_rule", {"op": "remove", "zone": "home",
                         "rule": {"kind": "port", "port": "8000-8100", "protocol": "udp"}}))
check("a forward names its destination with the agent's keys",
      built(const.SERVICE_ADD_FIREWALL_RULE,
            {"zone": "home", "kind": "forward", "port": "80", "protocol": "tcp",
             "to_address": "192.0.2.10", "to_port": "8080"})[1]["rule"],
      {"kind": "forward", "port": "80", "protocol": "tcp", "toaddr": "192.0.2.10", "toport": "8080"})
check("a field the kind does not use is not sent",
      built(const.SERVICE_ADD_FIREWALL_RULE,
            {"zone": "home", "kind": "service", "service": "ssh", "port": "22"})[1]["rule"],
      {"kind": "service", "service": "ssh"})
for kind, data, missing in (
        ("service", {}, "service"),
        ("port", {"port": "22"}, "protocol"),
        ("forward", {"port": "80", "protocol": "tcp", "to_port": "80"}, "to_address")):
    err = raises(f"a {kind} rule without {missing}", actions.MissingField, actions.build_command,
                 const.SERVICE_ADD_FIREWALL_RULE, {"zone": "home", "kind": kind, **data})
    check(f"a {kind} rule without {missing} names the field", getattr(err, "field", None), missing)

check("an interface move",
      built(const.SERVICE_SET_INTERFACE_ZONE, {"interface": "lanBridge", "zone": "home"}),
      ("interface_zone", {"interface": "lanBridge", "zone": "home"}, const.FIREWALL_TIMEOUT))

# --- Wi-Fi and PPPoE: values as typed, absent fields left out ------------------
# No trimming, no case folding, no re-encoding: an SSID or a passphrase in any
# script reaches the agent as it was typed, spaces included.
SSID = " 客人网络 "
SECRET = " pässwörd 密码 "
check("a new network",
      built(const.SERVICE_CREATE_WIFI_NETWORK,
            {"ssid": SSID, "password": SECRET, "security": "WPA3-SAE", "bridge": "guestBridge"}),
      ("wifi_create", {"ssid": SSID, "password": SECRET, "security": "WPA3-SAE", "bridge": "guestBridge"},
       const.WIFI_TIMEOUT))
check("an open network has no password key",
      built(const.SERVICE_CREATE_WIFI_NETWORK, {"ssid": "cafe", "security": "Open"})[1],
      {"ssid": "cafe", "security": "Open"})
check("a rename sends only the new name",
      built(const.SERVICE_UPDATE_WIFI_NETWORK, {"ssid": "guests", "new_ssid": "visitors"})[:2],
      ("wifi_update", {"ssid": "guests", "new_ssid": "visitors"}))
check("a passphrase change sends only the passphrase",
      built(const.SERVICE_UPDATE_WIFI_NETWORK, {"ssid": "guests", "password": SECRET})[1],
      {"ssid": "guests", "password": SECRET})
check("hiding, isolating and bands go as booleans and a list",
      built(const.SERVICE_UPDATE_WIFI_NETWORK, {"ssid": "guests", "hidden": True, "isolated": False, "bands": ["5"]})[1],
      {"ssid": "guests", "hidden": True, "isolated": False, "bands": ["5"]})
check("a 5 GHz radio change, with the longer wait a restart and a radar listen need",
      built(const.SERVICE_SET_WIFI_RADIO, {"band": "5", "channel": 52, "width": 80}),
      ("wifi_radio", {"band": "5", "channel": 52, "width": 80}, const.RADIO_TIMEOUT))
check("the radio wait outlasts restart + listen + restart back", const.RADIO_TIMEOUT >= 90 + 30 + 60 + 90 + 30, True)
check("a deletion",
      built(const.SERVICE_DELETE_WIFI_NETWORK, {"ssid": SSID})[:2], ("wifi_delete", {"ssid": SSID}))
check("PPPoE credentials",
      built(const.SERVICE_SET_PPPOE_CREDENTIALS, {"username": "user@isp.example", "password": SECRET}),
      ("pppoe_credentials", {"username": "user@isp.example", "password": SECRET}, const.PPPOE_TIMEOUT))
check("a PPPoE user name alone keeps the password",
      built(const.SERVICE_SET_PPPOE_CREDENTIALS, {"username": "user@isp.example"})[1],
      {"username": "user@isp.example"})
# --- actions on the host: one agent action each, the data copied as it is ----
check("a service restart names the unit as the agent's topics do",
      built(const.SERVICE_RESTART_SERVICE, {"service": "networkmanager"}),
      ("restart_service", {"service": "networkmanager"}, const.SERVICE_TIMEOUT))
check("a VM command",
      built(const.SERVICE_CONTROL_VM, {"vm": "Windows-LTSC", "command": "stop"}),
      ("vm_command", {"vm": "Windows-LTSC", "command": "stop"}, const.VM_TIMEOUT))
check("a hostapd reload takes nothing",
      built(const.SERVICE_RELOAD_WIFI, {}), ("wifi_reload", {}, const.WIFI_TIMEOUT))
check("the guest VPN switch sends a boolean",
      built(const.SERVICE_SET_GUEST_VPN, {"enabled": False}),
      ("guest_vpn", {"enabled": False}, const.GUEST_VPN_TIMEOUT))
check("a UPS battery test takes nothing",
      built(const.SERVICE_TEST_UPS_BATTERY, {}), ("ups_battery_test", {}, const.UPS_TIMEOUT))
# --- DHCP reservations: the label as typed, in any script, or no key at all ----
LABEL = "مطبخ 厨房 Café"
check("a reservation with a label",
      built(const.SERVICE_RESERVE_ADDRESS, {"mac": "02-00-00-00-00-0A", "ip": "192.168.0.50", "label": LABEL}),
      ("dhcp_reserve", {"mac": "02-00-00-00-00-0A", "ip": "192.168.0.50", "label": LABEL}, const.DHCP_TIMEOUT))
check("a reservation without a label sends no label key, never null",
      built(const.SERVICE_RESERVE_ADDRESS, {"mac": "02:00:00:00:00:0a", "ip": "192.168.0.50"})[1],
      {"mac": "02:00:00:00:00:0a", "ip": "192.168.0.50"})
check("an empty label is still sent: it clears the label",
      built(const.SERVICE_RESERVE_ADDRESS, {"mac": "02:00:00:00:00:0a", "ip": "192.168.0.50", "label": ""})[1],
      {"mac": "02:00:00:00:00:0a", "ip": "192.168.0.50", "label": ""})
check("a release names the MAC only",
      built(const.SERVICE_RELEASE_ADDRESS, {"mac": "02:00:00:00:00:0a", "ip": "192.168.0.50"}),
      ("dhcp_release", {"mac": "02:00:00:00:00:0a"}, const.DHCP_TIMEOUT))
check("the DHCP actions carry the dashboard's attribute names",
      (const.ATTR_MAC, const.ATTR_IP, const.ATTR_LABEL), ("mac", "ip", "label"))
# The VPN switch waits for NetworkManager (90 s in the agent): the caller must outlast it.
check("the VPN switch outlasts the agent's activation", const.GUEST_VPN_TIMEOUT > 90, True)

TAKES_NOTHING = (const.SERVICE_RELOAD_WIFI, const.SERVICE_TEST_UPS_BATTERY)
check("every action that takes data needs it",
      sorted(s for s in const.SERVICES if s not in TAKES_NOTHING),
      sorted(s for s in const.SERVICES if s not in TAKES_NOTHING
             and raises(f"{s} needs its data", KeyError, actions.build_command, s, {}) is not None))
raises("an unknown action is refused", ValueError, actions.build_command, "reboot", {})

# --- the agent's result ------------------------------------------------------
ok = {"ok": True, "action": "create", "ssid": "party", "applied": "restart"}
check("a successful result is answered as it is", actions.check_result(ok), ok)
for bad in (None, "ok", [], {}, {"ok": "yes"}, {"success": True}):
    raises(f"{bad!r} is not a result", protocol.ProtocolError, actions.check_result, bad)


def failure(result):
    err = raises(f"{result} is a failure", actions.AgentFailure, actions.check_result, result)
    return (err.translation_key, err.placeholders, err.request_fault) if err else None


check("a refusal names its reason and the interface in the way",
      failure({"ok": False, "failed": "refused", "detail": "interface-uplink", "interface": "wan0"}),
      ("refused_interface_uplink", {"reason": "interface-uplink", "interface": "wan0"}, True))
check("a refusal without interface",
      failure({"ok": False, "failed": "refused", "detail": "zone-inactive"}),
      ("refused_zone_inactive", {"reason": "zone-inactive", "interface": ""}, True))
check("a reason this version does not know still raises, with the reason",
      failure({"ok": False, "failed": "refused", "detail": "interface-quarantined", "interface": "x"}),
      ("refused_other", {"reason": "interface-quarantined", "interface": "x"}, True))
check("an invalid field is the caller's fault",
      failure({"ok": False, "failed": "invalid", "detail": "password-wpa2"}),
      ("failed_invalid", {"detail": "password-wpa2"}, True))
check("a firewalld failure is the host's",
      failure({"ok": False, "failed": "runtime", "detail": "Error: ALREADY_ENABLED"}),
      ("failed_runtime", {"detail": "Error: ALREADY_ENABLED"}, False))
check("a unit the agent does not watch is the caller's fault",
      failure({"ok": False, "failed": "unknown-service", "detail": "sshd"}),
      ("failed_unknown_service", {"detail": "sshd"}, True))
check("a refused virsh call is the host's",
      failure({"ok": False, "failed": "virsh", "detail": "domain is already running"}),
      ("failed_virsh", {"detail": "domain is already running"}, False))
check("a tunnel that did not follow the switch is the host's",
      failure({"ok": False, "failed": "switch", "detail": "no_config"}),
      ("failed_switch", {"detail": "no_config"}, False))
check("a code with a dash maps to its key",
      failure({"ok": False, "failed": "unknown-network"}),
      ("failed_unknown_network", {"detail": ""}, True))
check("a code this version does not know still raises, with the code",
      failure({"ok": False, "failed": "quota", "detail": "x"}),
      ("failed_other", {"code": "quota", "detail": "x"}, False))

# --- DHCP reservations: failures --------------------------------------------
# The dashboard reads the failure back from the key: failed_<code with _>.
NEW_DHCP_CODES = ("not-connected", "guest-network", "wrong-network", "reserved-address", "address-taken",
                  "address-leased", "legacy", "pending-restart", "unknown-reservation", "bridge-down")
for code in NEW_DHCP_CODES:
    check(f"{code} is a known failure", code in actions.FAILURES, True)
    check(f"{code} maps to failed_<code>", actions.failure_key(code), "failed_" + code.replace("-", "_"))
    check(f"{code} is the caller's to fix, not the host's",
          failure({"ok": False, "failed": code}) and failure({"ok": False, "failed": code})[2], True)
check("a DHCP invalid field names itself",
      failure({"ok": False, "failed": "invalid", "detail": "label"}),
      ("failed_invalid", {"detail": "label"}, True))
check("a DHCP file that cannot be written is the host's",
      failure({"ok": False, "failed": "write", "detail": "EACCES"}), ("failed_write", {"detail": "EACCES"}, False))

# --- the session rules are those nivuus_vpn applies ----------------------------
# Stated in both integrations (see protocol.py): the same messages must mean the
# same thing to both.
def outcome(fn, *args):
    try:
        return ("ok", fn(*args))
    except Exception as err:  # noqa: BLE001 -- the exception's shape is compared
        return (type(err).__name__, str(err))


SESSION_CASES = (
    ("is_auth_required", ({"type": "auth_required"},)),
    ("is_auth_required", ("auth_required",)),
    ("check_auth_result", ({"type": "auth_result", "success": True},)),
    ("check_auth_result", ({"type": "auth_result", "success": False, "error": "Invalid token"},)),
    ("check_auth_result", ({"id": "welcome", "success": True},)),
    ("reply_for", ({"id": "welcome", "success": True}, "c1")),
    ("reply_for", ({"type": "event", "feature": "vpn"}, "c1")),
    ("reply_for", ({"id": "c1", "success": True, "data": {"ok": True}}, "c1")),
    ("reply_for", ({"id": "c1", "success": False, "error": "Unknown feature: admin"}, "c1")),
    ("reply_for", ({"id": "error", "success": False, "error": "Unknown message type"}, "c1")),
    ("reply_for", ("text", "c1")),
    ("close_error", (1008, "Authentication failed")),
    ("close_error", (1001, "Server shutting down")),
    ("close_error", (None, "")),
    ("auth_message", ("t0ken",)),
)
for name, args in SESSION_CASES:
    def repr_of(result):
        kind, value = result
        return (kind, str(value) if isinstance(value, Exception) else value)
    check(f"{name}{args!r} means the same in both integrations",
          repr_of(outcome(getattr(protocol, name), *args)),
          repr_of(outcome(getattr(vpn_payloads, name), *args)))
check("an agent too old for the admin feature is reported in its own words",
      outcome(protocol.reply_for, {"id": "c1", "success": False, "error": "Unknown feature: admin"}, "c1"),
      ("AgentError", "Unknown feature: admin"))

# --- manifest and translations ------------------------------------------------
manifest = json.loads((INTEGRATION / "manifest.json").read_text())
check("the manifest names the domain", manifest["domain"], const.DOMAIN)
check("the integration has a config flow", manifest["config_flow"], True)
check("no requirement beyond Home Assistant itself", manifest["requirements"], [])

strings, languages = check_translations(INTEGRATION, check)
check("nivuus_wizard ships English and French", languages, ["en", "fr"])

for key in const.CONFIG_ERRORS:
    check(f"config.error.{key} is translated", key in strings["config"]["error"], True)

# Every key an action can raise must be a sentence, with the placeholders the
# code fills: a missing one shows as a raw key, a surplus one as "{detail}".
EXPECTED_PLACEHOLDERS = {
    "not_configured": [], "cannot_connect": [], "invalid_auth": [], "timeout": [],
    "agent_error": ["reason"], actions.KEY_MISSING_FIELD: ["field"],
    actions.KEY_FAILED_OTHER: ["code", "detail"],
    actions.KEY_REFUSED_OTHER: ["interface", "reason"],
}
exceptions = strings["exceptions"]
for key in actions.exception_keys() + ("not_configured", "cannot_connect", "invalid_auth",
                                       "timeout", "agent_error"):
    check(f"exceptions.{key} is translated", key in exceptions, True)
    if key not in exceptions:
        continue
    used = placeholders(exceptions[key]["message"])
    if key in EXPECTED_PLACEHOLDERS:
        check(f"exceptions.{key} uses its placeholders", used, EXPECTED_PLACEHOLDERS[key])
    elif key.startswith("refused_"):
        check(f"exceptions.{key} only uses what a refusal carries",
              set(used) <= {"reason", "interface"}, True)
    else:
        check(f"exceptions.{key} only uses what a failure carries", set(used) <= {"detail"}, True)
check("no exception message is left without a raiser",
      sorted(set(exceptions) - set(actions.exception_keys())),
      ["agent_error", "cannot_connect", "invalid_auth", "not_configured", "timeout"])

# Every action and every field has a name and a description, or Home Assistant
# shows the raw key in its action picker.
described = strings["services"]
check("every action is described", sorted(described), sorted(const.SERVICES))
import yaml  # noqa: E402
declared = yaml.safe_load((INTEGRATION / "services.yaml").read_text())
declared = {name: body for name, body in declared.items() if not name.startswith(".")}
check("services.yaml declares every action", sorted(declared), sorted(const.SERVICES))
for name, body in declared.items():
    check(f"{name}: every declared field is described",
          sorted((body or {}).get("fields", {})), sorted(described.get(name, {}).get("fields", {})))
icons = json.loads((INTEGRATION / "icons.json").read_text())["services"]
check("every action has an icon", sorted(icons), sorted(const.SERVICES))

# --- nothing of one household in a public repository ---------------------------
check("the default agent address is this machine", const.DEFAULT_WS_HOST, "127.0.0.1")

if failures:
    print("\n".join(failures))
    sys.exit(1)
print("test_wizard_actions: ok")
