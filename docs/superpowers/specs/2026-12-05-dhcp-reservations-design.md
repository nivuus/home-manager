# DHCP reservations from Home Assistant: design

Date: 2026-12-05. This spans two repositories:
- `nivuus/mqtt`: the system agent and the "Serveur" dashboard (`ha-dashboard/`);
- `nivuus/home-manager`: the `nivuus_wizard` integration's admin actions.

## Why

Some local integrations keep the address a device had when they were set up, and
do not follow it when the DHCP server later gives the device another one: the
device silently drops out of Home Assistant.

The router is the Nivuus host. Until now, a fixed address meant a `dhcp-host` line
typed by hand into `/etc/NetworkManager/dnsmasq-shared.d/domain.conf`, plus a LAN
restart.

What is asked for:

- **Fix a device's address from Home Assistant, choosing device by device,**
  rather than "every device keeps its first address automatically".
- **The existing reservations are managed in Home Assistant too:** the
  hand-written lines move to where the agent manages them.
- **It is done from the "Serveur" dashboard's Network page,**
  `/nivuus-dashboard/network`.

## Goals

- On the Network page, an administrator sees every fixed address: its device,
  MAC, address, network and label.
- From that page, an administrator can:
  - fix the address of a device that is connected now (its current address is
    offered);
  - change the address or label of an existing reservation;
  - remove a reservation.
- Adding, changing or removing a reservation never cuts the network.
- The same changes are available as admin-only actions, for scripts and
  automations.

## Non-goals

- The guest network (`publicBridge`). Its devices are not offered, and an address
  in its subnet is refused (`guest-network`): guests are passing devices.
- Picking a device that is not connected right now, by typing a MAC. Existing
  reservations can still be changed and removed whether or not their device is
  connected.
- IPv6.
- Hostnames or DNS names for reserved devices.
- A form under Settings → Integrations. The dashboard is the one place.

## Anti-goals (a failure even if it "works")

- Any change from the dashboard that restarts dnsmasq or re-activates a bridge.
  A restart cuts the LAN and Wi-Fi for about a minute, and the devices and
  services that depend on them with it.
- A non-administrator, or the MQTT broker, being able to change reservations.
  Home Assistant is one broker client for all its users
  (`docs/claude/mqtt-admin-commands.md`).
- Two devices ending up with the same reserved address.
- A partially written reservation file that dnsmasq reads.
- A reservation that the page shows as changed or removed while dnsmasq still
  applies the old one.

## Constraints found on the host

- **dnsmasq instances.** The DHCP/DNS is NetworkManager 1.52's "shared" dnsmasq
  2.91, one instance per bridge (`localBridge` 192.168.0.0/24, `publicBridge` .2,
  `internalBridge` .3), all reading `dnsmasq-shared.d/`.
  - Their pid files are `/run/nm-dnsmasq-<bridge>.pid`.
  - They run as `nobody`, and NetworkManager never respawns them.
- **The hosts directory.** `domain.conf` names it:
  `dhcp-hostsdir=/etc/dnsmasq-dhcp-hosts.d` (root 0755, readable by `nobody`).
  - dnsmasq reads a **new or changed** file in it through inotify, with no signal.
  - A **deleted** file, or a changed one, keeps its old record until dnsmasq gets
    SIGHUP.
  - SIGHUP is harmless: it re-reads that directory and the blocklist servers-file,
    and clears the DNS cache. Leases are kept.
  - All instances read the directory. A record outside an instance's range is
    ignored by that instance, so the address alone decides the network.
- **`domain.conf` is read only at start.** Its `dhcp-host=MAC,IP` lines are
  loaded once. They cannot be changed or removed live: that is why they must move
  into the directory (Migration below).
  - `internalBridge` (the VM's network) has no address while its VM is off, so
    no subnet is known for it then.
- **When a reservation takes effect.** At the device's next renewal: within at
  most the bridge's lease time.
  Reserving the address a device already holds changes nothing visible.
- **The agent.** It runs as root, with no sandboxing in its unit. It already reads
  the lease files (`ConnectedDevices`) and publishes, per bridge,
  `connected_devices_<bridge>_devices`. That entity's `devices` attribute carries
  `ip`, `mac`, `hostname`, `vendor`, `lease_time` and `connection_type`.
- **How privileged changes travel.** They reach the agent over its token
  WebSocket, in feature `admin` (`src/features/admin/adminWebSocketHandlers.ts`).
  HA calls them through `nivuus_wizard`'s admin-only actions, and the dashboard's
  edit cards call those actions (`ha-dashboard/src/edit/admin-service.js`).
  - Refusals are structured results (`ok`, else `failed` and `detail` as codes),
    never thrown. The card words them in the user's language.
  - What a value may be is the agent's rule.
  - Dashboard cards read the agent's entities for current values and never write
    them.

## Approaches considered

- **A. Admin action through the agent, chosen by the owner.** The agent owns
  reservations, one file per device in the watched directory, and publishes them
  as an entity. The dashboard edits them through `nivuus_wizard`'s admin-only
  actions. It follows the existing admin path, needs no restart, and is admin-only
  by construction.
- **B. One "fixed IP" switch per device**, through MQTT discovery. Rejected:
  - it creates an entity for every passing phone;
  - its commands would travel on broker topics that HA may publish for any user
    or automation.
- **C. HA writes the files itself.** Rejected: the HA container has no access to
  the host's `/etc`, and must not get it.

## Design

### Agent (`nivuus/mqtt`, `src/`)

A reservation store owns `/etc/dnsmasq-dhcp-hosts.d/`.

- **One file per reservation**, named after the MAC in lowercase with dashes
  (`02-00-00-00-00-01.conf`). It holds:
  - a first comment line with the label (`# <label>`);
  - one hostsfile line, `aa:bb:cc:dd:ee:ff,192.168.0.68`.
- **Writing.** The file is written to a temporary name in the same directory,
  then renamed. The temporary name must be one dnsmasq does not read; the builder
  confirms which names it skips in the dnsmasq 2.91 source. Mode 0644.
- **Files it does not own.** A file in the directory that does not parse as one of
  ours, or holds another MAC than the one its name gives, is reported (`foreign`)
  and never rewritten or deleted. The MACs and addresses it names, read best
  effort, are taken: dnsmasq applies them too (`address-taken`, detail = the file).

Published entity, read-only through MQTT discovery like the other sensors:
`dhcp_reservations` (unique_id `<device id>_dhcp_reservations_list`).
- Its state is the count.
- Its attributes:
  - `reservations`: a list of `{mac, ip, label, bridge}`, with `bridge` computed
    from the address;
  - `hostsdir_configured`: whether `domain.conf` names the directory;
  - `legacy`: the `dhcp-host=MAC,IP` lines still in `domain.conf`, as
    `{mac, ip, bridge}`. The list is empty after the migration.
  - `stale_bridges`: the bridges whose running dnsmasq started before the last
    change to `domain.conf`. That start time is read from `/proc/<pid>/stat`. Such
    an instance still applies lines that are no longer in the file.
- It is republished after every change and at start.

`admin` actions (WebSocket, same answer shape as the others):

| Action | Params | Does |
|---|---|---|
| `dhcp_reserve` | `mac`, `ip`, `label?` | Creates or replaces the reservation of `mac`. Writes the file. Sends SIGHUP when it replaced an existing file, since inotify alone would leave the old record. |
| `dhcp_release` | `mac` | Removes the file, then sends SIGHUP. |

- **Reserving a new MAC.** The MAC must belong to a device currently on
  `localBridge` or `internalBridge` (`ConnectedDevices` data); never on
  `publicBridge`. A MAC that already has a reservation can be
  changed whether its device is connected or not.
- **Refusals, as codes:**
  - `mac` is malformed or multicast;
  - the device is not connected (for a new reservation only);
  - `ip` is not an IPv4 address in the subnet of the bridge the device is on (for
    an existing reservation, the bridge of its current address). A device is never
    given an address on another network: dnsmasq would ignore it;
  - `ip` is a bridge's own, network or broadcast address;
  - `ip` is already reserved for another MAC;
  - `ip` is currently leased to another MAC;
  - the label holds a line break or exceeds 64 characters, counted as Unicode
    code points. Any script is allowed;
  - the reservation exists, its device is not connected and its bridge is down,
    so its network is unknown (`bridge-down`): it can be released, not changed.
- **The answer** tells whether the address differs from the device's current one
  (`moves_at_renewal: true`), so the card can say so.
- **SIGHUP target:** each bridge's `/run/nm-dnsmasq-<bridge>.pid`, signalled only
  when `/proc/<pid>/cmdline` is dnsmasq started with that pid file. A missing or
  stale pid file is reported in the result, never thrown: an instance that is not
  running reads the files fresh when it starts. SIGHUP only, never a restart.
- **Before and during the migration (the agent enforces it, not only the
  card).** Scripts call the same actions, so the card alone cannot guard this.
  - **Legacy lines.** A `legacy` line still in `domain.conf` counts for the
    conflict checks: its MAC and its address are taken. `dhcp_reserve` and
    `dhcp_release` refuse to touch a legacy MAC (`legacy`).
  - **Stale bridges.** Any reserve or release whose address (old or new) lies on a
    bridge listed in `stale_bridges` is refused (`pending-restart`). That instance
    would apply it only half.
  - **Result.** Nothing is ever half-applied, whatever calls the action.
- **No MQTT command topic.** These changes exist only on the admin WebSocket.
- **Package.** It creates the directory (root, 0755) if absent and never edits
  `domain.conf`.

### Admin actions (`nivuus/home-manager`, `nivuus_wizard`)

`nivuus_wizard.reserve_address` (`mac`, `ip`, `label?`) and
`nivuus_wizard.release_address` (`mac`), registered with
`async_register_admin_service`.
- They answer the agent's result and raise a translated error on a refusal,
  exactly like the existing actions.
- `actions.py` (no HA import) maps them, tested by `make test`.
- Schemas, the admin check and transport are tested by `make test-ha`.
- Translations go in `strings.json`, `translations/en.json` and
  `translations/fr.json`.

### Dashboard (`nivuus/mqtt`, `ha-dashboard/`), Network page

A new edit card, `custom:nivuus-reservations-card`, modelled on `zone-card.js`
(same look, `dom.js`, `admin-service.js`). It is placed on the Network view after
the interfaces and before the per-bridge device tables.

```
Fixed addresses                                   [mdi:ip-network-outline]
  Imprimante du bureau   02:00:00:00:00:01   192.168.0.68   Local    [Edit] [Delete]
  Virtual machine        02:00:00:00:00:02   192.168.3.40   Internal [Edit] [Delete]
  …
  ── Fix an address ──
  Device   [ select: connected devices without a reservation ▾ ]
  Address  [ 192.168.0.68 ]   (pre-filled with its current address)
  Label    [               ]  (pre-filled with hostname or vendor)
                                                         [Fix]
```

- **Rows.**
  - Each row shows the label, else the connected device's hostname or vendor,
    else the MAC.
  - Edit turns the row into the address and label fields, with Save and Cancel.
  - Delete asks for confirmation on the line itself.
  - Rows are sorted by address.
- **The device list** comes from the `devices` attributes of `localBridge` and
  `internalBridge`, never `publicBridge`. Each choice
  reads `hostname or vendor or MAC — current IP`.
- **After a save:**
  - If the address moves, the card says the device takes it at its next renewal.
  - A refusal is worded from `src/i18n/*-admin.js`, French and English, like the
    zone card.
- **Non-administrators** see the card disabled with the reason, as the other edit
  cards do. If `hostsdir_configured` is false, the card says reservations cannot
  apply and why. Files the agent does not manage are listed by name.
- **Device tables.** The per-bridge device tables gain a "Fixed" mark on reserved
  devices.
- **Names** are shown verbatim, whatever their script.

### Migration of the hand-written lines (once, at deployment)

A command of the agent's executable,
`mqtt-system-agent migrate-dhcp-hosts [--dry-run] [--label <mac>=<text>]...`, run
as root by the operator, never by the package's maintainer scripts. Unknown
options are refused.

1. Refuse unless `domain.conf` names the hosts directory (`dhcp-hostsdir=`): the
   lines would otherwise be removed for files nobody reads.
2. Back up `domain.conf` to `/var/backups/nivuus/`, outside every directory
   dnsmasq loads.
3. For each `dhcp-host=MAC,IP` line, write the reservation file.
   - **Label.** It is the comment line just above, if there is one; otherwise it is
     empty, and the dashboard falls back to hostname or vendor. A comment longer
     than the 64-code-point limit gives an empty label and is logged in full; it is
     never cut. A `--label <mac>=<text>` replaces it; a text the label rules refuse
     is refused, never cut.
   - **Existing file.** If a file already exists for that MAC with the same
     address, it is kept. With a different address, or a file the agent does not
     own at that name or naming that MAC or address, the command stops before
     changing anything and names the conflict.
4. Remove those lines from `domain.conf` (they are printed), and add a comment
   pointing to the dashboard.
5. Validate with `dnsmasq --test`. On failure, restore `domain.conf` and its
   times, remove the written files, and print each step.

Until dnsmasq restarts, the running instances still hold the old lines in memory.
Changing or removing a migrated reservation would therefore be half-applied, and
the second anti-goal forbids that. So the migration ends with one LAN restart of
each bridge's connection.
- A bridge that is down (a VM's network while the VM is off) is restarted when it
  next comes up.
- The restart happens at a time the owner chooses.
- **Until then.** The bridge stays in `stale_bridges`. The card shows its rows as
  "applies after the next network restart", and the agent refuses changes to them
  (`pending-restart`).
- **Before the migration.** Legacy lines are shown read-only with "to migrate",
  and the agent refuses changes to them (`legacy`).

## Left to the builder

- The exact refusal codes, and the module layout in the agent: one module next to
  `features/network`, a few hundred lines at most.
- Whether the store hangs off `connected_devices` or gets its own `agent.yaml`
  entry.
- What the actions answer when the HA side is newer than the agent.
- Whether `dhcp_reserve` with an unchanged address and label is a no-op success.
  Chosen: it rewrites the file and HUPs again (tested).
- The card's file layout. `zone-card.js` is 232 lines; the new card stays under
  500, split if needed.

## Operator steps after release

1. Update the agent (`nivuus update mqtt`), deploy the dashboard
   (`scripts/deploy-ha-dashboard.sh`, then point the resource at it), update
   `home-manager`, and restart HA for the integration's new actions.
2. Run the migration with `--dry-run`, read the plan, then run it for real; then
   the LAN restart, at a time the owner chooses.
3. Check the Network page shows every migrated reservation, and that `legacy` and
   `stale_bridges` are empty.
4. Fix one device from the card, then read `/etc/dnsmasq-dhcp-hosts.d/` and the
   dnsmasq log. There must be no restart, and the next renewal must keep the
   address.
