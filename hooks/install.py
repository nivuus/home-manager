#!/usr/bin/env python3
"""Install phase of the home-manager package: lay the stack down on the target.

The stack/ subtree IS the deployment directory, byte for byte, so laying it
down is a recursive copy -- there is no file list to keep up to date, and so
no file forgotten when a service is added. Two exceptions, removed AFTER the
copy: the environment template (it has done its job) and the development
overlay.

FOUR RULES CARRY THE REST.

1. NOTHING THAT CARRIES DATA IS OVERWRITTEN. config/ holds the automations,
   the database, the secrets and the tokens of a whole house; mosquitto/passwd
   the broker accounts; zigbee2mqtt/configuration.yaml the network_key of the
   Zigbee network; .env the MQTT secrets. This phase also runs on an
   already installed machine (`install.py --root /`), where a rewrite would
   silently destroy all of that. Keys missing from .env are ADDED, present
   ones are left alone -- EXCEPT ONE, COMPOSE_FILE, and only to remove a
   reference that rule 4 has just made invalid (see scrub_dev_overlay()): the
   only rewrite of an existing value this hook allows itself, because leaving
   it as is breaks the stack more surely than it protects it.

2. ANSWERS ARE VALIDATED BEFORE THE FIRST WRITE. The hook reads its context
   on stdin, and the standalone path the contract exists to allow -- a
   hand-written config.json -- goes through no validator. An unknown radio
   mode must fail the phase before the copy, not halfway through it.

3. WHAT BEARS THE PACKAGE'S NAME IS REPLACED, NOT MERGED.
   config/custom_components/personas_home/ and nivuus_vpn/ (and
   config/www/nivuus-sections-masonry/) are CODE laid down under a
   directory that rule 1 protects because it carries data. The
   copy merges: a module removed between two versions, or a stale
   __pycache__, would survive the update and Home Assistant would load it.
   See OWNED_TREES -- the list names only what this package laid down, never
   the neighbouring integrations.

   mosquitto/mosquitto.conf has one more, narrow exception: it is rewritten
   when, and only when, its directives are those of a configuration this
   package once laid down -- the move to per-client MQTT accounts, see
   hooks/mqtt_accounts.py. The accounts file that move needs,
   mosquitto/dynamic-security.json, is created when absent and never touched
   again: the broker owns it.

4. THE DEVELOPMENT FILE DOES NOT SHIP. docker-compose.dev.yml mounts
   repositories that exist only on its author's machine; elsewhere docker
   would create empty directories that Home Assistant would load as broken
   integrations. It is therefore removed from the deployment directory on
   EVERY pass, reinstalls included -- which can leave a pre-existing .env
   referencing a file that just disappeared; rule 1 says what the hook does
   about it.
"""
import argparse
import json
import os
import secrets
import shutil
import sys

import frontend_module
import mqtt_accounts
import mqtt_clients
import safe_files

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STACK = os.path.join(HERE, "stack")

DEST_REL = "opt/nivuus/home-manager"
TEMPLATE_NAME = "env.template"
DEV_OVERLAY = "docker-compose.dev.yml"

RADIO_MODES = ("reseau", "usb")

# Files that carry data: never overwritten if they already exist. Paths are
# relative to the deployment directory.
#
# zigbee2mqtt/configuration.yaml is the most dangerous of the three: it holds
# the network_key and pan_id of the network. Overwriting it does not "break"
# zigbee2mqtt, it forms ANOTHER network -- and every paired device stays on the
# old one, silent, without a single error message.
PRESERVED = (
    "config/configuration.yaml",
    "mosquitto/mosquitto.conf",
    "zigbee2mqtt/configuration.yaml",
)

# Files rendered from the template, with the same @KEYS@ as the .env, and
# created by render_templates() only when absent -- the copy never lays one
# down, see there. zigbee2mqtt reads its port from ITS file, not from the
# environment, so the wizard's answer must be written there on the first
# pass -- and never on a later one.
RENDERED = ("zigbee2mqtt/configuration.yaml",)

# The zigbee2mqtt frontend token, referenced by the template as
# '!secret.yaml auth_token'. Created once with a random value, never
# overwritten: replacing it would only lock the owner's browser out.
Z2M_SECRET = "zigbee2mqtt/secret.yaml"

# Directories that bear this package's name: DELETED then copied again.
#
# They live under config/, which rule 1 protects -- but rule 1 protects DATA,
# and these carry CODE. A plain merge would keep a module removed between two
# versions, or a stale __pycache__, alive there: ghost files Home Assistant
# would load without a word.
#
# The list names ONLY what this package laid down. The neighbours in
# custom_components/ belong to the satellite packages and to the machine's
# owner; taking them along would uninstall the pantry while updating the
# base.
OWNED_TREES = (
    "config/custom_components/personas_home",
    "config/custom_components/nivuus_vpn",
    "config/custom_components/nivuus_wizard",
    "config/www/nivuus-sections-masonry",
)


def emit(event):
    print(json.dumps(event), flush=True)


def text_answer(answers, key, default=""):
    value = answers.get(key, default)
    if not isinstance(value, str):
        raise ValueError(f"la reponse {key!r} attend une chaine, recu {value!r}")
    return value.strip() or default


def parse_env(text):
    """The keys defined in a .env, in reading order."""
    keys = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            keys.append(stripped.partition("=")[0].strip())
    return keys


def env_values(text):
    """The key=value pairs of a .env."""
    values = {}
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key, _, value = stripped.partition("=")
            values[key.strip()] = value.strip()
    return values


def merge_env(existing, rendered):
    """The existing .env, extended with only the keys it does not have yet.

    Nothing existing is touched: not the values, not the comments, not the
    order. New keys are appended at the end under a header saying where they
    come from.
    """
    have = set(parse_env(existing))
    added = [line for line in rendered.splitlines()
             if "=" in line and not line.strip().startswith("#")
             and line.partition("=")[0].strip() not in have]
    if not added:
        return existing
    tail = "\n# --- Ajoute par le package home-manager ---\n" + "\n".join(added)
    return existing.rstrip("\n") + "\n" + tail + "\n"


def scrub_dev_overlay(text):
    """Remove DEV_OVERLAY from COMPOSE_FILE in an EXISTING .env.

    Rule 4: DEV_OVERLAY is deleted from the deployment directory on every
    pass, reinstalls included. But an already present .env (so NEVER
    rewritten -- rule 1) may have been rendered by an earlier version of the
    hook, when the overlay was still deployed, and its COMPOSE_FILE still
    names it. A reference to a missing file in COMPOSE_FILE makes EVERY
    `docker compose` command impossible on the stack -- not only the
    development ones, ALL of them, `restart homeassistant` included. It is
    the only value of an existing .env this hook may rewrite, and only that
    one: never a missing key, never a value that does not name a file this
    hook has just removed.
    """
    lines = text.splitlines()
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = line.partition("=")
        if key.strip() != "COMPOSE_FILE":
            continue
        parts = [p for p in value.split(":") if p and p != DEV_OVERLAY]
        lines[i] = f"{key}={':'.join(parts)}"
    body = "\n".join(lines)
    return body + "\n" if text.endswith("\n") else body


def render_env(values):
    with open(os.path.join(STACK, TEMPLATE_NAME)) as fh:
        text = fh.read()
    for key, value in values.items():
        text = text.replace(f"@{key}@", value)
    return text


def copy_stack(dest):
    """Copy stack/ to dest without overwriting PRESERVED and without laying
    down a single RENDERED template: render_templates() writes those,
    finished."""
    keep = {os.path.normpath(os.path.join(dest, rel)) for rel in PRESERVED
            if os.path.lexists(os.path.join(dest, rel))}
    keep |= {os.path.normpath(os.path.join(dest, rel)) for rel in RENDERED}

    def copy_unless_preserved(src, dst):
        # The copy SKIPS the templates, and what already exists among
        # PRESERVED rather than
        # overwriting it and writing it back afterwards: between the two, a
        # crash or a container restart would find the packaged file in place
        # of the installation's -- for mosquitto.conf, a Dynamic Security
        # configuration with no accounts file, i.e. every client locked out.
        if os.path.normpath(dst) in keep:
            return dst
        return shutil.copy2(src, dst)

    # What this package owns is removed BEFORE the copy, which lays it down
    # whole again. copytree has no "replace": without this pass it merges,
    # and the files of an earlier version stay.
    #
    # Absence is the only normal case. Any other error (a symbolic link, a
    # denied permission) must stop the phase: swallowing it would let
    # copytree write through the link, outside what this package owns.
    for rel in OWNED_TREES:
        path = os.path.join(dest, rel)
        if os.path.lexists(path):
            shutil.rmtree(path)

    shutil.copytree(STACK, dest, symlinks=True, dirs_exist_ok=True,
                    copy_function=copy_unless_preserved)

    for name in (TEMPLATE_NAME, DEV_OVERLAY):
        path = os.path.join(dest, name)
        if os.path.exists(path):
            os.remove(path)


def ensure_z2m_secret(dest):
    """Create zigbee2mqtt/secret.yaml with a random frontend token, once.

    Through safe_files like the broker credentials next to it: O_EXCL makes
    "create only if absent" a single step, O_NOFOLLOW refuses a planted
    link, and the mode is exactly 0600 whatever the umask. An existing file,
    whatever it holds, is left exactly as it is. Returns the report lines.
    """
    path = os.path.join(dest, Z2M_SECRET)
    if os.path.lexists(path):
        return []
    safe_files.require_plain_dir(os.path.dirname(path))
    safe_files.create_exclusive(
        path, f"auth_token: {secrets.token_hex(32)}\n", 0o600)
    return [f"{Z2M_SECRET} created: zigbee2mqtt frontend token"]


def render_file(path, values):
    """The text of the template at `path`, its @KEYS@ replaced."""
    with open(path) as fh:
        text = fh.read()
    for key, value in values.items():
        text = text.replace(f"@{key}@", value)
    return text


def unrendered_templates(dest, values):
    """The RENDERED files already in place that still hold a placeholder this
    hook renders, as (relative path, placeholders) pairs.

    Such a file is a template that an install interrupted between the copy
    and the rendering left behind, when the two were separate steps. It is
    installation data all the same (zigbee2mqtt may have written to it), so
    it is reported, never rewritten.
    """
    found = []
    for rel in RENDERED:
        text = safe_files.read_text(os.path.join(dest, rel)) or ""
        left = [f"@{key}@" for key in values if f"@{key}@" in text]
        if left:
            found.append((rel, left))
    return found


def render_templates(dest, values):
    """Create each absent RENDERED file from its template, finished.

    A template visible in the deployment directory, even for an instant,
    would be "preserved" by the next run and never rendered again. So the
    text is rendered in memory and put in place by a rename: the file is
    either absent or complete, whatever interrupts the phase. A file already
    present carries the real configuration and is left alone -- injecting
    the wizard's answers again would replace the live Zigbee network with a
    new one. Returns the relative paths created.
    """
    created = []
    for rel in RENDERED:
        path = os.path.join(dest, rel)
        if os.path.lexists(path):
            continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        safe_files.write_atomic(
            path, render_file(os.path.join(STACK, rel), values), 0o644)
        created.append(rel)
    return created


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", required=True)
    parser.add_argument("--root", default="/")
    args = parser.parse_args()

    ctx = json.load(sys.stdin)
    answers = ctx.get("answers") or {}
    root = args.root.rstrip("/") or "/"

    # Rule 2: validate before laying down the first byte.
    try:
        radio_mode = text_answer(answers, "radio_mode", "reseau")
        if radio_mode not in RADIO_MODES:
            raise ValueError(
                f"radio_mode attend l'un de {RADIO_MODES}, recu {radio_mode!r}")
        values = {
            "TZ": text_answer(answers, "timezone", "Europe/Paris"),
            "SLZB_HOST": text_answer(answers, "slzb_host", "192.168.0.79"),
            "THREAD_PORT": text_answer(answers, "thread_port", "6638"),
            "ZIGBEE_PORT": text_answer(answers, "zigbee_port", "7638"),
            "RCP_BAUDRATE": text_answer(answers, "rcp_baudrate", "460800"),
            "THREAD_DEVICE": text_answer(answers, "thread_device",
                                         "/dev/ttyACM0"),
            "ZIGBEE_DEVICE": text_answer(answers, "zigbee_device",
                                         "/dev/ttyACM1"),
            "THREAD_TXPOWER": text_answer(answers, "thread_txpower", "20"),
            "BACKBONE_IF": text_answer(answers, "backbone_if", "localBridge"),
        }
    except ValueError as exc:
        print(f"home-manager install: {exc}", file=sys.stderr)
        return 1

    # The USB overlay is merged only in USB mode: it follows from the radio
    # mode, it is not one more question.
    compose_files = "docker-compose.yml"
    if radio_mode == "usb":
        compose_files += ":docker-compose.usb.yml"
    values["COMPOSE_FILE"] = compose_files

    dest = os.path.join(root, DEST_REL)
    env_path = os.path.join(dest, ".env")
    env_existed = os.path.isfile(env_path)
    existing_env = {}
    if env_existed:
        with open(env_path) as fh:
            existing_env = env_values(fh.read())

    # Rule 2 again: a template left unrendered by an interrupted install is
    # found before the first write. zigbee2mqtt cannot open a radio at
    # tcp://@SLZB_HOST@..., and nothing in its log points back to this hook.
    try:
        stale = unrendered_templates(dest, values)
    except (OSError, ValueError) as exc:
        print(f"home-manager install: {exc}", file=sys.stderr)
        return 1
    for rel, left in stale:
        print(f"home-manager install: {rel} still holds the template "
              f"placeholder(s) {', '.join(left)}: an earlier install was "
              "interrupted before rendering it. Delete the file and re-run "
              "to have it rendered from the answers, or replace the "
              "placeholders by hand", file=sys.stderr)
    if stale:
        return 1

    # Rule 2 again: the MQTT accounts are read and checked before the first
    # write, so a password file that cannot be carried over, an accounts
    # file that lacks one of its accounts or a planted symbolic link stops
    # the phase with the old configuration still in place.
    with open(os.path.join(STACK, mqtt_accounts.CONF_REL)) as fh:
        broker_template = fh.read()
    try:
        broker_plan = mqtt_accounts.plan(dest, broker_template, existing_env)
        mqtt_clients.require_safe_targets(root, dest)
        safe_files.require_regular_or_absent(os.path.join(dest, Z2M_SECRET))
    except ValueError as exc:
        print(f"home-manager install: {exc}", file=sys.stderr)
        return 1

    # The order below is the guarantee, each step durable before the next:
    # every secret the accounts file is built from is in .env before it,
    # and the accounts file is complete before any Dynamic Security
    # configuration is on disk -- laid by the copy on a fresh install, or
    # rewritten by migrate_conf() on an existing one. A failure at any step
    # leaves a broker that still starts with every account it had.
    emit({"event": "progress", "pct": 20, "msg": "MQTT accounts"})
    try:
        if broker_plan["new_secrets"]:
            os.makedirs(dest, exist_ok=True)
            safe_files.write_atomic(env_path, merge_env(
                safe_files.read_text(env_path) or "",
                "".join(f"{key}={value}\n" for key, value
                        in broker_plan["new_secrets"].items())), 0o600)
        report = mqtt_accounts.write_accounts(dest, broker_plan)

        emit({"event": "progress", "pct": 25, "msg": "Depose de la pile"})
        copy_stack(dest)

        report += mqtt_accounts.migrate_conf(dest, broker_template,
                                             broker_plan)

        # After the copy and the migration, so that nothing can fail between
        # a template and its rendering: there is no template on disk at all.
        rendered_now = render_templates(dest, values)

        # Each client the hook created an account for receives its password
        # where it reads it. Done on every pass from what .env holds, so a
        # run interrupted after the accounts file still ends up wired.
        report += mqtt_clients.deliver(
            root, dest, {**existing_env, **broker_plan["new_secrets"]},
            rendered_now)
    except (OSError, ValueError) as exc:
        print(f"home-manager install: MQTT accounts: {exc}", file=sys.stderr)
        return 1
    for line in report:
        emit({"event": "progress", "pct": 55, "msg": line})
        if line.startswith("WARNING"):
            print(f"home-manager install: {line}", file=sys.stderr)

    try:
        for line in ensure_z2m_secret(dest):
            emit({"event": "progress", "pct": 60, "msg": line})
    except (OSError, ValueError) as exc:
        print(f"home-manager install: zigbee2mqtt frontend token: {exc}",
              file=sys.stderr)
        return 1

    try:
        for line in frontend_module.sync_fragment(dest):
            emit({"event": "progress", "pct": 62, "msg": line})
    except (OSError, ValueError) as exc:
        print(f"home-manager install: sections masonry fragment: {exc}",
              file=sys.stderr)
        return 1

    emit({"event": "progress", "pct": 65, "msg": "Rendu de la configuration"})
    rendered = render_env(values)
    on_disk = safe_files.read_text(env_path)
    if not env_existed and on_disk is not None:
        # This run created .env with the admin secret alone: the template
        # comes first, the secret is kept after it.
        rendered = merge_env(rendered, on_disk)
    elif env_existed:
        rendered = merge_env(on_disk, rendered)
        # DEV_OVERLAY has just been removed from the deployment directory
        # (rule 4), even on this reinstall. If the COMPOSE_FILE this .env
        # already carried still named it, leaving it as is would break every
        # `docker compose` command on the stack -- see scrub_dev_overlay().
        rendered = scrub_dev_overlay(rendered)
        emit({"event": "progress", "pct": 75,
              "msg": ".env existant conserve, variables manquantes ajoutees"})
    # 0600 from its creation, replaced atomically: the .env carries the
    # broker's admin secret.
    safe_files.write_atomic(env_path, rendered, 0o600)

    emit({"event": "progress", "pct": 90,
          "msg": f"Domotique deposee dans /{DEST_REL}"})
    emit({"event": "done"})
    return 0


if __name__ == "__main__":
    sys.exit(main())
