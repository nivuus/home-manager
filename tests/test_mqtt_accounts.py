#!/usr/bin/env python3
"""The move to per-client MQTT accounts must not lock a single client out,
must never rewrite a configuration its owner edited, and must never touch an
accounts file the broker already owns.

These are the file-level guarantees. That Mosquitto accepts the files and
enforces the roles is proven against the real broker by
tests/broker_dynsec_container.py (make test-broker).

Run: python3 tests/test_mqtt_accounts.py
"""
import base64
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "hooks"))
import mqtt_accounts as ma  # noqa: E402

HOOK = REPO / "hooks" / "install.py"
DEST_REL = "opt/nivuus/home-manager"
TEMPLATE = (REPO / "stack" / "mosquitto" / "mosquitto.conf").read_text()
LEGACY = ("# Mosquitto Configuration\n# hand-written comment\n\n"
          + "\n".join("  " + d for d in ma.LEGACY_CONFS["password-file"])
          + "\n")
HASH = ("$7$101$" + base64.b64encode(b"s" * 12).decode()
        + "$" + base64.b64encode(b"h" * 64).decode())

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


def verify(encoded, password):
    """Check a $7$ hash the way Mosquitto's pw__verify_sha512_pbkdf2 does."""
    _, kind, iterations, salt, digest = encoded.split("$")
    assert kind == "7"
    return hashlib.pbkdf2_hmac(
        "sha512", password.encode(), base64.b64decode(salt),
        int(iterations), 64) == base64.b64decode(digest)


def topic_matches(filter_, topic):
    """MQTT filter matching, for the checks on the role table."""
    f, t = filter_.split("/"), topic.split("/")
    for i, level in enumerate(f):
        if level == "#":
            return True
        if i >= len(t) or (level != "+" and level != t[i]):
            return False
    return len(f) == len(t)


def run(root, answers=None):
    ctx = json.dumps({"answers": answers or {}})
    return subprocess.run(
        [sys.executable, str(HOOK), "--phase", "install", "--root",
         str(root)], input=ctx, capture_output=True, text=True)


def install(root, conf=None, passwd=None, dynsec=None, env=None):
    data = pathlib.Path(root) / DEST_REL / "mosquitto"
    data.mkdir(parents=True)
    for name, content in (("mosquitto.conf", conf), ("passwd", passwd),
                          ("dynamic-security.json", dynsec)):
        if content is not None:
            (data / name).write_text(content)
    if env is not None:
        (pathlib.Path(root) / DEST_REL / ".env").write_text(env)
    return data


def env_admin(root):
    for line in (pathlib.Path(root) / DEST_REL / ".env").read_text() \
            .splitlines():
        if line.startswith(ma.ADMIN_ENV_KEY + "="):
            return line.partition("=")[2]
    return None


def clients(data):
    doc = json.loads((data / "dynamic-security.json").read_text())
    return {c["username"]: c for c in doc["clients"]}


# --- recognising a configuration ------------------------------------------
check("the template is current", ma.conf_state(TEMPLATE, TEMPLATE), "current")
check("the 2026-08-28 template, recommented and reindented, is legacy",
      ma.conf_state(LEGACY, TEMPLATE), "legacy")
check("one extra directive makes it unknown",
      ma.conf_state(LEGACY + "max_connections 10\n", TEMPLATE), "unknown")
check("one directive changed makes it unknown",
      ma.conf_state(LEGACY.replace("tls_version tlsv1.2",
                                   "tls_version tlsv1.3"), TEMPLATE),
      "unknown")

# --- the password file ----------------------------------------------------
check("hashed lines are carried verbatim",
      ma.parse_passwd(f"mqtt:{HASH}\n\nother:$argon2id$v=19$x\n"),
      [("mqtt", HASH), ("other", "$argon2id$v=19$x")])
for bad in ("mqtt:plaintext\n", "nocolon\n", ":$7$x\n"):
    try:
        ma.parse_passwd(bad)
        failures.append(f"{bad!r} should be refused")
    except ValueError:
        pass

# --- the hash the hook draws ----------------------------------------------
encoded = ma.encode_pbkdf2("s3cret", 1000, b"\x01" * 64)
check("$7$ encoding: 64-byte salt, 64-byte hash",
      [len(base64.b64decode(p)) for p in encoded.split("$")[3:]], [64, 64])
check("$7$ encoding verifies like Mosquitto", verify(encoded, "s3cret"), True)
check("a wrong password does not verify", verify(encoded, "other"), False)

# --- the role table -------------------------------------------------------
doc = ma.build_dynsec(encoded, [("mqtt", HASH)])
roles = {r["rolename"]: r["acls"] for r in doc["roles"]}
check("role names are unique", len(roles), len(doc["roles"]))
for client in doc["clients"]:
    for role in client["roles"]:
        check(f"{client['username']} has a defined role",
              role["rolename"] in roles, True)
check("publishing is denied by default",
      doc["defaultACLAccess"]["publishClientSend"], False)
check("subscribing is denied by default",
      doc["defaultACLAccess"]["subscribe"], False)


def may_publish(role, topic):
    """First matching publishClientSend ACL, highest priority first."""
    acls = sorted((a for a in roles[role]
                   if a["acltype"] == "publishClientSend"),
                  key=lambda a: -a["priority"])
    for acl in acls:
        if topic_matches(acl["topic"].replace("%u", "robot"), topic):
            return acl["allow"]
    return doc["defaultACLAccess"]["publishClientSend"]


command = "system_agent/nivuus/reboot/set"
check("the legacy role exists only next to carried accounts",
      "legacy-full-access" in {r["rolename"] for r in
                               ma.build_dynsec(encoded, [])["roles"]}, False)
check("only HA, the agent, the operator and legacy accounts may publish "
      "the agent's commands",
      sorted(r for r in roles if may_publish(r, command)),
      ["home-assistant", "legacy-full-access", "operator", "system-agent"])
# Home Assistant is one broker client for all its users: it may not publish
# the commands that change the firewall, the Wi-Fi networks or the PPPoE
# credentials. Topics as the agent subscribes to them (nivuus/mqtt).
ADMIN_COMMANDS = (
    "system_agent/nivuus/firewalld_manager/rule/set",
    "system_agent/nivuus/firewalld_manager/enp3s0_zone_select/set",
    "system_agent/nivuus/firewalld_manager/lanBridge_zone_select/set",
    "system_agent/nivuus/hostapd_manager/new_ssid_input/set",
    "system_agent/nivuus/hostapd_manager/new_password_input/set",
    "system_agent/nivuus/hostapd_manager/new_security_select/set",
    "system_agent/nivuus/hostapd_manager/new_bridge_select/set",
    "system_agent/nivuus/hostapd_manager/command/add_hotspot",
    "system_agent/nivuus/hostapd_manager/network_1/name/set",
    "system_agent/nivuus/hostapd_manager/network_1/password/set",
    "system_agent/nivuus/hostapd_manager/network_2/security/set",
    "system_agent/nivuus/hostapd_manager/network_1/command/apply",
    "system_agent/nivuus/hostapd_manager/network_2/command/delete",
    "system_agent/nivuus/pppoe_credentials/username_input/set",
    "system_agent/nivuus/pppoe_credentials/password_input/set",
    "system_agent/nivuus/pppoe_credentials/command/save_credentials",
    "system_agent/another-host/firewalld_manager/rule/set",
    # The host actions (adminHostHandlers.ts in nivuus/mqtt): restart a unit,
    # power a VM, reload hostapd, switch the guest VPN, test the UPS battery.
    "system_agent/nivuus/systemd_services/docker/restart",
    "system_agent/nivuus/systemd_services/networkmanager/restart",
    "system_agent/nivuus/vm_manager/Windows/command",
    "system_agent/nivuus/hostapd_manager/command/reload_hostapd",
    "system_agent/nivuus/guest_vpn/switch/set",
    "system_agent/nivuus/ups_monitor/command/battery_test",
)
check("Home Assistant may publish none of the admin-only commands",
      [t for t in ADMIN_COMMANDS if may_publish("home-assistant", t)], [])
for role in ("system-agent", "operator", "legacy-full-access"):
    check(f"{role} still publishes the admin-only commands",
          [t for t in ADMIN_COMMANDS if not may_publish(role, t)], [])
# What Home Assistant keeps: everything that is not one of those changes.
# The update entities stay on MQTT on purpose: Home Assistant itself makes
# update.install admin-only (tests/ha/test_admin_contract.py), and denying
# their command topics would break the native update card for administrators.
for topic in (command,
              "system_agent/nivuus/apt_updates/apt/command",
              "system_agent/nivuus/docker_updates/homeassistant/command",
              "system_agent/nivuus/docker_updates/tdarr-node/command",
              "system_agent/nivuus/pppoe_credentials/command/test_connection",
              "system_agent/nivuus/vm_manager/Windows/state",
              "zigbee2mqtt/lamp/set", "homeassistant/status"):
    check(f"Home Assistant still publishes {topic}",
          may_publish("home-assistant", topic), True)
check("the denials outrank every allow of the role",
      min(a["priority"] for a in roles["home-assistant"] if not a["allow"])
      > max(a["priority"] for a in roles["home-assistant"] if a["allow"]),
      True)

check("zigbee2mqtt may not overwrite the agent's discovery",
      may_publish("zigbee2mqtt", "homeassistant/switch/nivuus/x/config"),
      False)
check("zigbee2mqtt publishes device discovery",
      may_publish("zigbee2mqtt", "homeassistant/light/0x00124b/l/config"),
      True)
for role, acls in roles.items():
    for acl in acls:
        for level in acl["topic"].split("/"):
            if "%" in level:
                check(f"{role}: substitution fills a whole level",
                      level in ("%u", "%c"), True)

# --- fresh install --------------------------------------------------------
with tempfile.TemporaryDirectory() as root:
    # An answer left over from the time the wizard asked for the password
    # of a shared account: it must create nothing.
    proc = run(root, {"mqtt_password": "wizard-pw"})
    check("fresh install succeeds", proc.returncode, 0)
    data = pathlib.Path(root) / DEST_REL / "mosquitto"
    check("the template is laid down", (data / "mosquitto.conf").read_text(),
          TEMPLATE)
    path = data / "dynamic-security.json"
    check("dynamic-security.json is 0600",
          oct(path.stat().st_mode & 0o777), "0o600")
    if os.geteuid() == 0:
        check("dynamic-security.json belongs to the broker uid",
              path.stat().st_uid, ma.MOSQUITTO_UID)
    found = clients(data)
    admin = env_admin(root)
    check("the admin secret lands in .env", bool(admin), True)
    check("the admin client verifies with it",
          verify(found[ma.ADMIN_USERNAME]["encoded_password"], admin), True)
    check("a fresh install has no shared account", "mqtt" in found, False)
    check("no client of a fresh install has unrestricted legacy access",
          [name for name, c in found.items()
           if {"rolename": "legacy-full-access"} in c["roles"]], [])
    check("no backup on a fresh install",
          (data / "mosquitto.conf.pre-dynsec").exists(), False)

    before = {p: p.read_bytes() for p in (path, data / "mosquitto.conf",
                                          pathlib.Path(root) / DEST_REL
                                          / ".env")}
    run(root, {"mqtt_password": "another"})
    check("a second pass rewrites nothing",
          {p: p.read_bytes() for p in before}, before)

# --- existing install on the 2026-08-28 configuration ---------------------
with tempfile.TemporaryDirectory() as root:
    data = install(root, conf=LEGACY, passwd=f"mqtt:{HASH}\n",
                   env="TZ=Europe/Paris\n")
    proc = run(root, {"mqtt_password": "ignored"})
    check("migration succeeds", proc.returncode, 0)
    found = clients(data)
    check("mqtt is carried with its hash, verbatim",
          found["mqtt"]["encoded_password"], HASH)
    check("mqtt keeps full access",
          found["mqtt"]["roles"], [{"rolename": "legacy-full-access"}])
    # Which device logs in as what is the operator's knowledge: accounts
    # are carried as they are, and no client is created next to them.
    check("a migration creates no client next to the carried accounts",
          sorted(found), sorted([ma.ADMIN_USERNAME, "mqtt"]))
    check("the carried full access is reported on stderr",
          "legacy-full-access" in proc.stderr, True)
    check("the configuration is migrated",
          (data / "mosquitto.conf").read_text(), TEMPLATE)
    check("the previous configuration is backed up, byte for byte",
          (data / "mosquitto.conf.pre-dynsec").read_text(), LEGACY)
    check("the password file is left as is",
          (data / "passwd").read_text(), f"mqtt:{HASH}\n")
    check("the existing .env keeps its values, gains the admin secret",
          ((pathlib.Path(root) / DEST_REL / ".env").read_text()
           .startswith("TZ=Europe/Paris\n"), bool(env_admin(root))),
          (True, True))

# --- a configuration its owner edited -------------------------------------
with tempfile.TemporaryDirectory() as root:
    edited = LEGACY + "max_connections 10\n"
    data = install(root, conf=edited, passwd=f"mqtt:{HASH}\n")
    proc = run(root)
    check("an edited configuration does not fail the phase",
          proc.returncode, 0)
    check("it is left untouched", (data / "mosquitto.conf").read_text(),
          edited)
    check("no accounts file for a configuration that will not load it",
          (data / "dynamic-security.json").exists(), False)
    check("and the hook says so on stderr",
          "edited by hand" in proc.stderr, True)
    check("no admin secret is drawn", env_admin(root), None)

# --- an accounts file that lacks a password-file account ------------------
# Switching the configuration to Dynamic Security with this file would lock
# out every client still logging in as the missing account.
for label, users in (("a password-file account", ["fully-salon",
                                                   ma.ADMIN_USERNAME]),
                     ("the admin client", ["fully-salon", "mqtt"])):
    with tempfile.TemporaryDirectory() as root:
        owned = json.dumps({"clients": [{"username": u} for u in users],
                            "roles": []}) + "\n"
        data = install(root, conf=LEGACY, passwd=f"mqtt:{HASH}\n",
                       dynsec=owned)
        proc = run(root)
        check(f"an accounts file missing {label} stops the phase",
              proc.returncode, 1)
        check(f"missing {label}: the message names what is missing",
              ("mqtt" if "mqtt" not in users else ma.ADMIN_USERNAME)
              in proc.stderr, True)
        check(f"missing {label}: the configuration is not migrated",
              (data / "mosquitto.conf").read_text(), LEGACY)
        check(f"missing {label}: the accounts file is not rewritten",
              (data / "dynamic-security.json").read_text(), owned)
        check(f"missing {label}: nothing is laid down",
              (pathlib.Path(root) / DEST_REL / "docker-compose.yml")
              .exists(), False)

with tempfile.TemporaryDirectory() as root:
    data = install(root, conf=LEGACY, passwd=f"mqtt:{HASH}\n",
                   dynsec="not json\n")
    check("an unreadable accounts file stops the phase",
          run(root).returncode, 1)
    check("unreadable accounts file: the configuration is not migrated",
          (data / "mosquitto.conf").read_text(), LEGACY)

# --- an accounts file that carries every account --------------------------
with tempfile.TemporaryDirectory() as root:
    owned = json.dumps({"clients": [{"username": ma.ADMIN_USERNAME},
                                    {"username": "mqtt"},
                                    {"username": "fully-salon"}],
                        "roles": []}) + "\n"
    data = install(root, conf=LEGACY, passwd=f"mqtt:{HASH}\n", dynsec=owned)
    proc = run(root)
    check("a complete accounts file lets the migration through",
          proc.returncode, 0)
    check("an existing accounts file is never rewritten",
          (data / "dynamic-security.json").read_text(), owned)
    check("the configuration is migrated",
          (data / "mosquitto.conf").read_text(), TEMPLATE)
    check("no admin secret is invented for a file the hook did not write",
          env_admin(root), None)

# --- once migrated, accounts deleted on purpose are not required ----------
# The last step of the operator procedure deletes `mqtt` from the accounts
# file while mosquitto/passwd still has it: that must not block updates.
with tempfile.TemporaryDirectory() as root:
    owned = json.dumps({"clients": [{"username": ma.ADMIN_USERNAME}],
                        "roles": []}) + "\n"
    data = install(root, conf=TEMPLATE, passwd=f"mqtt:{HASH}\n",
                   dynsec=owned)
    check("a current configuration does not re-check deleted accounts",
          run(root).returncode, 0)

# --- the image the configuration needs ------------------------------------
# plugin_load, plugin_use and listener_allow_anonymous exist from 2.1 on; a
# floating tag could bring a broker that refuses this configuration.
import yaml  # noqa: E402
compose = yaml.safe_load((REPO / "stack" / "docker-compose.yml").read_text())
image = compose["services"]["mosquitto"]["image"]
check("the broker image is pinned by digest", "@sha256:" in image, True)
tag = image.split("@")[0].rpartition(":")[2]
parts = tag.split("-")[0].split(".")
version = tuple(int(p) for p in parts) if all(
    p.isdigit() for p in parts) else (0,)
check("the pinned broker is at least 2.1", version >= (2, 1), True)
check("the container proof runs the pinned image",
      "docker-compose.yml" in (REPO / "tests" /
                               "broker_dynsec_container.py").read_text(),
      True)

# --- an admin secret already in .env is reused ----------------------------
with tempfile.TemporaryDirectory() as root:
    data = install(root, conf=TEMPLATE,
                   env=f"{ma.ADMIN_ENV_KEY}=kept-secret\n")
    check("a recreated accounts file succeeds", run(root).returncode, 0)
    check("the .env secret is reused for a recreated accounts file",
          verify(clients(data)[ma.ADMIN_USERNAME]["encoded_password"],
                 "kept-secret"), True)
    check("and kept in .env", env_admin(root), "kept-secret")

# --- refused before the first write ---------------------------------------
with tempfile.TemporaryDirectory() as root:
    data = install(root, conf=LEGACY, passwd="mqtt:plaintext\n")
    proc = run(root)
    check("a plaintext password file stops the phase", proc.returncode, 1)
    check("the configuration is not touched",
          (data / "mosquitto.conf").read_text(), LEGACY)
    check("nothing else is laid down",
          (pathlib.Path(root) / DEST_REL / "docker-compose.yml").exists(),
          False)

with tempfile.TemporaryDirectory() as root:
    data = install(root, conf=LEGACY,
                   passwd=f"{ma.ADMIN_USERNAME}:{HASH}\n")
    check("an account already named like the admin stops the phase",
          run(root).returncode, 1)

if failures:
    print("\n".join(failures))
    sys.exit(1)
print("test_mqtt_accounts: OK")
