"""Constants for the Nivuus setup wizard integration.

No Home Assistant import here, on purpose: tests/test_wizard_actions.py reads
the keys below to prove every one of them is translated.
"""

DOMAIN = "nivuus_wizard"
NAME = "Nivuus server"

# Keys of the config entry. They keep the names the integration used before it
# was versioned, so an entry created then still loads.
CONF_WS_HOST = "ws_host"
CONF_WS_PORT = "ws_port"
CONF_WS_TOKEN = "ws_token"

# The agent listens on loopback only, and Home Assistant runs with
# network_mode: host, so 127.0.0.1 IS the agent.
DEFAULT_WS_HOST = "127.0.0.1"
DEFAULT_WS_PORT = 8766

# Wizard steps: what the owner chose to skip, and what each step asks.
CONF_SKIP_WIFI = "skip_wifi"
CONF_SKIP_PPPOE = "skip_pppoe"
CONF_SKIP_FIREWALL = "skip_firewall"
CONF_SKIP_VM = "skip_vm"
CONF_WIFI_SSID = "wifi_ssid"
CONF_WIFI_PASSWORD = "wifi_password"
CONF_WIFI_SECURITY = "wifi_security"
CONF_WIFI_BAND = "wifi_band"
CONF_PPPOE_USERNAME = "pppoe_username"
CONF_PPPOE_PASSWORD = "pppoe_password"
CONF_FIREWALL_ZONE = "firewall_zone"
CONF_FIREWALL_PORTS = "firewall_ports"
CONF_VM_AUTOSTART = "vm_autostart"

# What the agent accepts (src/features/wifi/securityProfiles.ts and
# src/websocket/wizard/hostapdConfig.ts in nivuus/mqtt). The agent checks again.
WIFI_SECURITY_OPTIONS = ("WPA2-PSK", "WPA3-SAE", "WPA2/WPA3-Mixed", "Open")
WIFI_BAND_OPTIONS = ("2.4GHz", "5GHz")
DEFAULT_WIFI_SECURITY = "WPA2-PSK"
DEFAULT_WIFI_BAND = "2.4GHz"

# Bounds on one exchange with the agent, in seconds. A read is a few commands.
# A firewall change is two firewall-cmd calls. A Wi-Fi change may restart
# hostapd (the agent bounds it at 90 s) and a PPPoE save may re-activate the
# link (nmcli, bounded at 100 s): the caller must outlast the agent, or it
# would report a failure while the agent is still applying the change.
QUERY_TIMEOUT = 30
FIREWALL_TIMEOUT = 45
WIFI_TIMEOUT = 150
# Moving the 5 GHz radio: a restart, up to 30 s plus a 60 s radar listen to reach the
# channel, and if it never does, a second restart back to the previous file (radioChange.ts).
RADIO_TIMEOUT = 330
PPPOE_TIMEOUT = 150
VM_TIMEOUT = 120
# A unit restart waits for systemctl (docker may take its stop timeout); a
# guest VPN switch waits for NetworkManager's activation (up to 90 s in the
# agent). Restarting docker restarts Home Assistant too: that reply never comes.
SERVICE_TIMEOUT = 150
GUEST_VPN_TIMEOUT = 150
UPS_TIMEOUT = 30
# A reservation is a file write and a SIGHUP to each running dnsmasq: seconds.
DHCP_TIMEOUT = 30

# Admin-only actions (services.py).
SERVICE_ADD_FIREWALL_RULE = "add_firewall_rule"
SERVICE_REMOVE_FIREWALL_RULE = "remove_firewall_rule"
SERVICE_SET_INTERFACE_ZONE = "set_interface_zone"
SERVICE_CREATE_WIFI_NETWORK = "create_wifi_network"
SERVICE_UPDATE_WIFI_NETWORK = "update_wifi_network"
SERVICE_DELETE_WIFI_NETWORK = "delete_wifi_network"
SERVICE_SET_WIFI_RADIO = "set_wifi_radio"
SERVICE_SET_PPPOE_CREDENTIALS = "set_pppoe_credentials"
# Admin-only actions on the host (src/features/admin/adminHostHandlers.ts in
# nivuus/mqtt): each was an MQTT button or switch any Home Assistant user could use.
SERVICE_RESTART_SERVICE = "restart_service"
SERVICE_CONTROL_VM = "control_vm"
SERVICE_RELOAD_WIFI = "reload_wifi"
SERVICE_SET_GUEST_VPN = "set_guest_vpn"
SERVICE_TEST_UPS_BATTERY = "test_ups_battery"
# Fixed DHCP addresses (src/features/network/DhcpReservationsFeature.ts in
# nivuus/mqtt): the dashboard's card.
SERVICE_RESERVE_ADDRESS = "reserve_address"
SERVICE_RELEASE_ADDRESS = "release_address"

SERVICES = (
    SERVICE_ADD_FIREWALL_RULE,
    SERVICE_REMOVE_FIREWALL_RULE,
    SERVICE_SET_INTERFACE_ZONE,
    SERVICE_CREATE_WIFI_NETWORK,
    SERVICE_UPDATE_WIFI_NETWORK,
    SERVICE_DELETE_WIFI_NETWORK,
    SERVICE_SET_WIFI_RADIO,
    SERVICE_SET_PPPOE_CREDENTIALS,
    SERVICE_RESTART_SERVICE,
    SERVICE_CONTROL_VM,
    SERVICE_RELOAD_WIFI,
    SERVICE_SET_GUEST_VPN,
    SERVICE_TEST_UPS_BATTERY,
    SERVICE_RESERVE_ADDRESS,
    SERVICE_RELEASE_ADDRESS,
)

ATTR_ZONE = "zone"
ATTR_KIND = "kind"
ATTR_SERVICE = "service"
ATTR_PORT = "port"
ATTR_PROTOCOL = "protocol"
ATTR_TO_ADDRESS = "to_address"
ATTR_TO_PORT = "to_port"
ATTR_INTERFACE = "interface"
ATTR_SSID = "ssid"
ATTR_NEW_SSID = "new_ssid"
ATTR_PASSWORD = "password"
ATTR_SECURITY = "security"
ATTR_BRIDGE = "bridge"
ATTR_HIDDEN = "hidden"
ATTR_ISOLATED = "isolated"
ATTR_BANDS = "bands"
ATTR_BAND = "band"
ATTR_CHANNEL = "channel"
ATTR_WIDTH = "width"
# The radios a network can be on, as the agent names them (networkSettings.ts).
WIFI_BANDS = ("2.4", "5")
ATTR_USERNAME = "username"
ATTR_VM = "vm"
ATTR_COMMAND = "command"
ATTR_ENABLED = "enabled"
ATTR_MAC = "mac"
ATTR_IP = "ip"
ATTR_LABEL = "label"

VM_COMMANDS = ("start", "stop", "restart")

RULE_KINDS = ("service", "port", "forward")

# Config-flow errors (strings.json, config.error).
ERROR_CANNOT_CONNECT = "cannot_connect"
ERROR_INVALID_AUTH = "invalid_auth"
ERROR_TIMEOUT = "timeout"
ERROR_AGENT = "agent_error"
ERROR_WIFI = "wifi_error"
ERROR_PPPOE = "pppoe_error"
ERROR_FIREWALL = "firewall_error"

CONFIG_ERRORS = (
    ERROR_CANNOT_CONNECT,
    ERROR_INVALID_AUTH,
    ERROR_TIMEOUT,
    ERROR_AGENT,
    ERROR_WIFI,
    ERROR_PPPOE,
    ERROR_FIREWALL,
)
