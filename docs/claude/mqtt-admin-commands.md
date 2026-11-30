# Admin-only server changes: who may ask the agent what

The mqtt system agent (nivuus/mqtt) changes the firewall, the Wi-Fi networks
and the PPPoE credentials as root. It takes those changes on two channels:

| Channel | Who can use it | Who is checked |
|---|---|---|
| MQTT command topics | every broker client whose role may publish them | nobody: Home Assistant is ONE client for all its users |
| Token WebSocket, `admin` feature | the holder of `NIVUUS_WS_TOKEN` | Home Assistant checks the caller is an administrator |

So Home Assistant makes those changes through the **admin-only actions of
`nivuus_wizard`** (`stack/config/custom_components/nivuus_wizard/services.py`),
and its broker role **may not publish the command topics**
(`ADMIN_COMMAND_TOPICS` in `hooks/mqtt_accounts.py`). The agent's own role and
the operator's still may. Both channels run the same code in the agent.

## The actions

`nivuus_wizard.add_firewall_rule`, `remove_firewall_rule`,
`set_interface_zone`, `create_wifi_network`, `update_wifi_network`,
`delete_wifi_network`, `set_pppoe_credentials`. Registered with
`async_register_admin_service`: a call made by a user who is not an
administrator is refused by Home Assistant before the agent is contacted; a
call without user (an automation) is allowed, since only administrators edit
automations. They answer the agent's structured result; a refusal is a
translated error (`exceptions` in `strings.json`), carrying the agent's code in
its placeholders.

- `actions.py` (no Home Assistant import) maps action data to the agent's
  command and the agent's result to a translation key: `make test`.
- The admin check, the schemas and the transport run against Home Assistant's
  own test helpers and a stand-in agent: `make test-ha` (a container; never the
  live Home Assistant).
- Home Assistant only checks the shape of a call. What a value may be is the
  agent's rule, on purpose: a second rule here would drift from the first.

## A fresh install

Nothing to do: the accounts file the hook creates carries the denials.

## An install whose accounts file already exists

The hook never edits `dynamic-security.json` (the broker owns it), so the
denials are added with `mosquitto_ctrl`. They take effect at once, without
restarting the broker. Do it LAST, once the agent, the integration and the
dashboard are updated: until then the dashboard's forms still publish these
topics.

`mqctl` is the helper of
`docs/superpowers/specs/2026-11-09-mqtt-per-client-accounts-design.md`.

```bash
# 0. Home Assistant must log in with its own client, holding this role. A
#    client carried over with legacy-full-access is not covered by what follows.
mqctl getClient homeassistant          # Roles: home-assistant
mqctl getRole home-assistant           # publishClientSend allow # (priority 0)

# 1. Deny the admin-only command topics (the list is ADMIN_COMMAND_TOPICS).
mqctl addRoleACL home-assistant publishClientSend 'system_agent/+/firewalld_manager/+/set' deny 10
mqctl addRoleACL home-assistant publishClientSend 'system_agent/+/hostapd_manager/+/set' deny 10
mqctl addRoleACL home-assistant publishClientSend 'system_agent/+/hostapd_manager/command/add_hotspot' deny 10
mqctl addRoleACL home-assistant publishClientSend 'system_agent/+/hostapd_manager/+/+/set' deny 10
mqctl addRoleACL home-assistant publishClientSend 'system_agent/+/hostapd_manager/+/command/+' deny 10
mqctl addRoleACL home-assistant publishClientSend 'system_agent/+/pppoe_credentials/+/set' deny 10
mqctl addRoleACL home-assistant publishClientSend 'system_agent/+/pppoe_credentials/command/save_credentials' deny 10

# 2. Read it back: seven "deny ... (priority: 10)" lines above "allow : #".
#    mosquitto_ctrl exits 0 on some failures ("Invalid ACL topic"): read its output.
mqctl getRole home-assistant
```

Rollback, in any order, also effective at once:

```bash
mqctl removeRoleACL home-assistant publishClientSend 'system_agent/+/firewalld_manager/+/set'
mqctl removeRoleACL home-assistant publishClientSend 'system_agent/+/hostapd_manager/+/set'
mqctl removeRoleACL home-assistant publishClientSend 'system_agent/+/hostapd_manager/command/add_hotspot'
mqctl removeRoleACL home-assistant publishClientSend 'system_agent/+/hostapd_manager/+/+/set'
mqctl removeRoleACL home-assistant publishClientSend 'system_agent/+/hostapd_manager/+/command/+'
mqctl removeRoleACL home-assistant publishClientSend 'system_agent/+/pppoe_credentials/+/set'
mqctl removeRoleACL home-assistant publishClientSend 'system_agent/+/pppoe_credentials/command/save_credentials'
```

Both sequences were run against Mosquitto 2.1.2 in an offline throwaway
container on 2026-11-16: after step 1 the eight sample commands published as
`homeassistant` were dropped while service restarts, the hostapd reload, the
PPPoE status check and zigbee2mqtt commands were still delivered; after the
rollback all were delivered again.

## What the denials leave to Home Assistant

Everything else under `system_agent/#`, including the buttons and switches the
agent declares through MQTT discovery (service restarts, virtual machines, APT
and Docker updates, the guest VPN switch, the hostapd reload). Those act on the
host too, and any Home Assistant user can press them. Closing them the same way
means one admin action each in this integration and one more denial here.

After the denials, the agent's `text`, `select` and `button` entities of the
three forms still exist in Home Assistant and do nothing when used from it: the
broker drops the publish without an error.

## Keep in step

A command topic added in the agent for one of these changes must be added to
`ADMIN_COMMAND_TOPICS`, to the commands above and to `tests/test_mqtt_accounts.py`.
