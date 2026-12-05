# Admin-only server changes: who may ask the agent what

The mqtt system agent (nivuus/mqtt) changes the firewall, the Wi-Fi networks
and the PPPoE credentials as root, and acts on the host: restarts the units it
watches, powers the VMs, reloads hostapd, switches the guest VPN, tests the UPS
battery. It takes those requests on two channels:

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
`delete_wifi_network`, `set_pppoe_credentials`, and since 1.2.0 the host
actions `restart_service`, `control_vm`, `reload_wifi`, `set_guest_vpn`,
`test_ups_battery`, and since 1.3.0 the DHCP reservations `reserve_address`
(`mac`, `ip`, optional `label`; no `label` key is sent when none is given, the
agent refuses a null and reads an omitted one as "no label") and
`release_address` (`mac`) -- agent actions `dhcp_reserve` and `dhcp_release`,
and since 1.4.0 `update_wifi_network` also takes `hidden`, `isolated` (booleans)
and `bands` (`["2.4"]`, `["5"]` or both), and `set_wifi_radio` (`band` = `"5"`,
`channel`, `width` in MHz) moves the 5 GHz radio -- agent action `wifi_radio`,
waited for up to `RADIO_TIMEOUT` (a restart, a radar listen, and a restart back
when the radio never gets there: the result's `rolledBack` picks
`failed_radio_restored` or `failed_radio_not_restored`). An older agent
refuses the new keys as malformed; the dashboard shows these fields only when
the agent publishes their values. Agent side: `nivuus/mqtt`
`docs/claude/wifi-settings.md`.
They have no MQTT topic, so no ACL line is needed (nor in the denials below).
Registered with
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
  live Home Assistant). The image is any Home Assistant image plus
  `pip install pytest-homeassistant` (not `pytest-homeassistant-custom-component`),
  which has no `make`: run `python -m pytest -q -p no:cacheprovider -p no:respx .`
  from `tests/ha` with the same docker flags.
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

# 1b. Since nivuus_wizard 1.2.0: the host actions. On a broker that already
#     has the seven lines above, run only these five.
mqctl addRoleACL home-assistant publishClientSend 'system_agent/+/systemd_services/+/restart' deny 10
mqctl addRoleACL home-assistant publishClientSend 'system_agent/+/vm_manager/+/command' deny 10
mqctl addRoleACL home-assistant publishClientSend 'system_agent/+/hostapd_manager/command/reload_hostapd' deny 10
mqctl addRoleACL home-assistant publishClientSend 'system_agent/+/guest_vpn/switch/set' deny 10
mqctl addRoleACL home-assistant publishClientSend 'system_agent/+/ups_monitor/command/battery_test' deny 10

# 2. Read it back: twelve "deny ... (priority: 10)" lines above "allow : #".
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

Rollback of step 1b alone (the host actions), leaving the seven above in place:

```bash
mqctl removeRoleACL home-assistant publishClientSend 'system_agent/+/systemd_services/+/restart'
mqctl removeRoleACL home-assistant publishClientSend 'system_agent/+/vm_manager/+/command'
mqctl removeRoleACL home-assistant publishClientSend 'system_agent/+/hostapd_manager/command/reload_hostapd'
mqctl removeRoleACL home-assistant publishClientSend 'system_agent/+/guest_vpn/switch/set'
mqctl removeRoleACL home-assistant publishClientSend 'system_agent/+/ups_monitor/command/battery_test'
```

Both sequences were run against Mosquitto 2.1.2 in an offline throwaway
container on 2026-11-16: after step 1 the eight sample commands published as
`homeassistant` were dropped while service restarts, the hostapd reload, the
PPPoE status check and zigbee2mqtt commands were still delivered; after the
rollback all were delivered again.

Step 1b and its rollback were run on 2026-11-30 against Mosquitto 2.1.2 in an
offline throwaway container, on an accounts file made by the previous hook
(seven denials): before, the six host-action commands published as
`homeassistant` were delivered; after, `getRole` showed twelve denials and
they were dropped while the APT and Docker install commands and the PPPoE
status check were still delivered; after the rollback, seven denials and all
delivered again.

## What the denials leave to Home Assistant

Everything else under `system_agent/#`, notably:

- **the APT and Docker `update` entities** (`apt_updates/apt/command`,
  `docker_updates/<service>/command`), on purpose. Home Assistant registers
  `update.install` and `update.skip` as admin-only, and `mqtt.publish` as
  well: a user who is not an administrator cannot make Home Assistant publish
  an install command. Denying the topics would break the native update card
  for administrators and close nothing. `tests/ha/test_admin_contract.py`
  pins that behaviour of Home Assistant, so an upgrade that relaxes it fails
  the suite.
- the PPPoE status check (`pppoe_credentials/command/test_connection`), which
  changes nothing.

After the denials, the agent's `text`, `select` and `button` entities of the
three forms still exist in Home Assistant and do nothing when used from it:
the broker drops the publish without an error.

The host-action buttons and the guest VPN switch do not stay: the agent
(nivuus/mqtt #63) stops declaring them and empties their retained discovery
configs at its next connection, so Home Assistant removes them (owner's
decision, 2026-11-30). Their entity ids disappear; a card still naming one
shows "entity not found". The guest VPN choice is read from
`binary_sensor.<device>_network_guest_vpn_enabled_sensor` instead.

No household delegation (owner's decision, 2026-11-30): VM start and the guest
VPN stay admin-only. A script run by a non-administrator is refused too (it
runs in the caller's context), and no helper or automation is to be added to
get around that.

## Keep in step

A command topic added in the agent for one of these changes must be added to
`ADMIN_COMMAND_TOPICS`, to the commands above and to `tests/test_mqtt_accounts.py`.
