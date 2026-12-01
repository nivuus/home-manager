# MQTT accounts: Dynamic Security

Design, evidence, live migration and rollback:
`docs/superpowers/specs/2026-11-09-mqtt-per-client-accounts-design.md`.
This page is the short version for whoever touches the broker next.

## Files

| File (under `/opt/nivuus/home-manager/`) | Owner | Written by |
|---|---|---|
| `mosquitto/mosquitto.conf` | installation data | the hook, only if it matches a `LEGACY_CONFS` entry |
| `mosquitto/mosquitto.conf.pre-dynsec` | rollback copy | the hook, once |
| `mosquitto/dynamic-security.json` | **the broker** (uid 1883, 0600) | the hook if absent, then only `mosquitto_ctrl` |
| `mosquitto/passwd` | legacy, read only | nobody since the migration |
| `mosquitto/acl_meross` | 8883 ACL | the operator |
| `.env` `MQTT_ADMIN_PASSWORD` | root, 0600 | the hook, once |
| `.env` `MQTT_HOMEASSISTANT_PASSWORD`, `MQTT_ZIGBEE2MQTT_PASSWORD`, `MQTT_SYSTEM_AGENT_PASSWORD` | root, 0600 | the hook, once, fresh install only |
| `zigbee2mqtt/mqtt-credentials.yaml` | zigbee2mqtt (0600) | the hook if absent, then zigbee2mqtt |
| `/etc/mqtt-system-agent.env` `MQTT_USERNAME`, `MQTT_PASSWORD` | the agent's package, root, 0600 | the hook, only when the file defines neither |

## Fresh install: one client per client, no shared account

`hooks/mqtt_clients.py` lists the clients the package knows by name
(`homeassistant`, `zigbee2mqtt`, `mqtt-system-agent`). When the hook creates
the accounts file and has no password-file account to carry over, each gets
its own client and role, and no `legacy-full-access` role exists. Passwords
are saved in `.env` first, then handed over on every pass (so an interrupted
run still ends up wired). Home Assistant's is typed once in its MQTT
integration: user `homeassistant`, password `MQTT_HOMEASSISTANT_PASSWORD`.

Robots, tablets and the operator's own account are created by hand
(`mqctl createClient` + `addClientRole`, see the spec). An install that
carried accounts over gets none of this automatically: follow the spec's
per-client procedure, then delete the carried accounts.

The wizard asks for no broker password any more. A `mqtt_password` answer
kept from an earlier version is ignored.

## Rules not to undo

- **The `home-assistant` role denies the agent's admin-only command topics**:
  see [mqtt-admin-commands.md](mqtt-admin-commands.md), which also has the
  `mosquitto_ctrl` commands for an accounts file that already exists.

- **Never edit `dynamic-security.json` while the broker runs**: the plugin
  rewrites it from memory after the next change and your edit is lost. Use
  `mosquitto_ctrl` (helper `mqctl` in the spec), or stop the broker first.
- **Never remove an entry from `LEGACY_CONFS`** in `hooks/mqtt_accounts.py`:
  an install that skipped releases still carries that configuration. When the
  packaged `mosquitto.conf` changes, add the previous directives there.
- **Rewrite `mosquitto.conf` in place, never by rename**: it is bind-mounted
  alone (`:ro`); a new inode stays invisible to the container.
- **Valetudo usernames are the robot identifiers**: the `valetudo` role uses
  `%u` to confine each robot to `valetudo/<identifier>/#` and its own
  discovery node.
- **8883 is not Dynamic Security**: anonymous + `acl_meross` via the
  acl-file plugin. `allow_anonymous false` stays global; only
  `listener_allow_anonymous true` on 8883 opens it.
- **`mosquitto_ctrl` exits 0 on some failures** (e.g. deleting an unknown
  client): read its output, then `getClient`.
- **Deleting a client withholds everything it retained**
  (`check_retain_source`, enforced since Mosquitto 2.1.3). zigbee2mqtt never
  re-sends discovery it finds retained, so a deleted account can take its
  entities with it at Home Assistant's next restart. Before or after a
  `deleteClient`, follow "Its retained messages go with it" in the spec;
  never set `check_retain_source false`.

## An edited configuration (hook WARNING)

The hook left `mosquitto.conf` alone because its directives match no known
packaged version, and created no accounts file. To migrate by hand, the
accounts file must exist BEFORE any Dynamic Security configuration is on
disk (Mosquitto 2.1 would otherwise generate an admin-only file and lock
every client out). Without touching the running broker until the last step:

1. keep your file aside (`cp mosquitto.conf ~/mosquitto.conf.mine`), then
   write the last packaged password-file configuration over it **in place**:
   `python3 -c 'import sys; sys.path.insert(0, "hooks"); import mqtt_accounts as m; print("\n".join(m.LEGACY_CONFS["password-file"]))' > /opt/nivuus/home-manager/mosquitto/mosquitto.conf`
   (run from the package checkout). It is a working configuration for the
   broker as it is today;
2. re-run the install phase: the configuration is now `legacy`, so the hook
   saves the admin secret in `.env`, creates `dynamic-security.json` from
   `mosquitto/passwd`, and only then rewrites the configuration to the
   template;
3. re-apply your own directives on top of the template (in place);
4. `docker compose up -d mosquitto`.

## Order the hook guarantees

Admin secret in `.env` (0600) -> accounts file (complete) -> Dynamic Security
configuration on disk. Every write in `mosquitto/` goes through
`hooks/safe_files.py` (`O_NOFOLLOW`, `O_EXCL`, fsync): the directory belongs
to uid 1883 and the hook writes there as root. Do not add a write there that
bypasses it. Tests: `tests/test_mqtt_migration_safety.py`.

## Image

Pinned by tag and digest in `stack/docker-compose.yml` (2.1.4-alpine). The
configuration needs >= 2.1; a 2.0 broker refuses `plugin_load`. Bump the pin
and re-run `make test-broker` together: a default can change in a patch
release without a ChangeLog line (2.1.3 started enforcing
`check_retain_source`), and the test asserts what the image does.

## Tests

`make test` covers the files; `DYNSEC_TEST_DIR=/root/work make test-broker`
proves the roles against the real image in `--network none` containers.
