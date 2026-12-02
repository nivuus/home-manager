#!/usr/bin/env python3
"""Does the convention check refuse exactly what the house convention forbids?

tools/automation_conventions.py reads an automations.yaml and names, per
automation, each convention it breaks. It knows no entity of any house: the
cases below are minimal dictionaries with placeholder entities.

Run: python3 tests/test_automation_conventions.py
"""
import pathlib
import subprocess
import sys
import tempfile

import yaml

sys.dont_write_bytecode = True

REPO = pathlib.Path(__file__).resolve().parents[1]
TOOL = REPO / "tools" / "automation_conventions.py"
sys.path.insert(0, str(REPO / "tools"))

import automation_conventions as ac  # noqa: E402

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


DESCRIPTION = (
    "Quoi : allume la lumière.\n"
    "Quand : quelqu'un arrive.\n"
    "Modèle : aucun.\n"
    "Repli : —\n"
    "Vers Persona : rien."
)


def conforming(**changes):
    """A minimal automation that breaks no convention, then the changes."""
    automation = {
        "id": "light_example_turn_on",
        "alias": "Lumière - Allumer à l'arrivée",
        "description": DESCRIPTION,
        "mode": "single",
        "triggers": [{"trigger": "state", "entity_id": "person.resident",
                      "to": "home"}],
        "conditions": [],
        "actions": [{"action": "light.turn_on",
                     "target": {"entity_id": "light.example"}}],
    }
    automation.update(changes)
    return {k: v for k, v in automation.items() if v is not None}


check("a conforming automation has no violation", ac.check(conforming()), [])

# --- required fields -------------------------------------------------------
check("missing_id", ac.check(conforming(id=None)), ["missing_id"])
check("an empty id is a missing id", ac.check(conforming(id="")),
      ["missing_id"])
check("missing_alias", ac.check(conforming(alias=None)), ["missing_alias"])
check("missing_mode", ac.check(conforming(mode=None)), ["missing_mode"])

# --- alias "Domain - Object" -----------------------------------------------
check("alias_format: no separator",
      ac.check(conforming(alias="Allumer la lumière")), ["alias_format"])
check("alias_format: empty side",
      ac.check(conforming(alias=" - Allumer")), ["alias_format"])
check("alias_format accepts any script",
      ac.check(conforming(alias="照明 - 点灯")), [])

# --- description labels ------------------------------------------------------
check("description_labels: no description",
      ac.check(conforming(description=None)), ["description_labels"])
check("description_labels: one label missing",
      ac.check(conforming(description=DESCRIPTION.replace("Repli :", "Repli"))),
      ["description_labels"])
check("description_labels: a label not at the start of a line",
      ac.check(conforming(description=DESCRIPTION.replace(
          "\nModèle :", " Modèle :"))),
      ["description_labels"])
# The fifth line names the persona the facts go to. Which persona is a fact
# of the house, not of this tool: any non-empty recipient is accepted.
check("the recipient line accepts any recipient",
      ac.check(conforming(description=DESCRIPTION.replace(
          "Vers Persona :", "Vers 助手 :"))), [])
check("description_labels: a recipient line without a recipient",
      ac.check(conforming(description=DESCRIPTION.replace(
          "Vers Persona :", "Vers :"))), ["description_labels"])
check("a non-breaking space before the colon is still the label",
      ac.check(conforming(description=DESCRIPTION.replace(
          "Quoi :", "Quoi :"))), [])

# --- legacy trigger syntax ---------------------------------------------------
check("legacy_platform",
      ac.check(conforming(triggers=[{"platform": "state",
                                     "entity_id": "person.resident"}])),
      ["legacy_platform"])
check("legacy_platform under the old `trigger` key",
      ac.check(conforming(triggers=None, trigger=[{"platform": "time",
                                                   "at": "07:00"}])),
      ["legacy_platform"])

check("legacy_platform in a wait_for_trigger",
      ac.check(conforming(actions=[{"wait_for_trigger": [
          {"platform": "state", "entity_id": "person.resident"}]}])),
      ["legacy_platform"])
check("a modern wait_for_trigger is fine",
      ac.check(conforming(actions=[{"wait_for_trigger": [
          {"trigger": "state", "entity_id": "person.resident"}]}])), [])

# --- device actions ----------------------------------------------------------
DEVICE_ACTION = {"device_id": "0123456789abcdef", "domain": "light",
                 "entity_id": "0123", "type": "turn_on"}
check("device_action", ac.check(conforming(actions=[DEVICE_ACTION])),
      ["device_action"])
check("device_action nested in a choose",
      ac.check(conforming(actions=[{"choose": [
          {"conditions": [], "sequence": [DEVICE_ACTION]}]}])),
      ["device_action"])
check("a device condition is not a device action",
      ac.check(conforming(actions=[{"if": [
          {"condition": "device", "device_id": "0123456789abcdef",
           "domain": "light", "entity_id": "0123", "type": "is_on"}],
          "then": [{"action": "light.turn_off",
                    "target": {"entity_id": "light.example"}}]}])), [])

# --- text sent straight to a human or a persona ------------------------------
for action in ("notify.mobile_app_example", "persistent_notification.create",
               "conversation.process", "personas_home.send_event"):
    check(f"direct_human_output: {action}",
          ac.check(conforming(actions=[{"action": action,
                                        "data": {"message": "x"}}])),
          ["direct_human_output"])
check("direct_human_output under the old `service` key",
      ac.check(conforming(actions=[{"service": "notify.notify",
                                    "data": {"message": "x"}}])),
      ["direct_human_output"])
check("direct_human_output nested in a sequence",
      ac.check(conforming(actions=[{"sequence": [
          {"action": "notify.notify", "data": {"message": "x"}}]}])),
      ["direct_human_output"])
check("direct_human_output in repeat, parallel, default and else",
      [ac.check(conforming(actions=[shape])) for shape in (
          {"repeat": {"count": 2, "sequence": [{"action": "notify.notify"}]}},
          {"parallel": [{"action": "notify.notify"}]},
          {"choose": [], "default": [{"action": "notify.notify"}]},
          {"if": [], "then": [], "else": [{"action": "notify.notify"}]})],
      [["direct_human_output"]] * 4)
check("a templated action is not mistaken for one",
      ac.check(conforming(actions=[{"action": "{{ target_action }}"},
                                   {"action": None}, {"action": 3}])), [])
check("an allowed automation may send text",
      ac.check(conforming(actions=[{"action": "notify.notify",
                                    "data": {"message": "x"}}]),
               frozenset({"light_example_turn_on"})), [])
# Automations created in the UI have numeric ids, which YAML loads as ints.
check("a numeric id is an id",
      ac.check(conforming(id=1712345678901)), [])
check("an allow list names numeric ids as text",
      ac.check(conforming(id=1712345678901,
                          actions=[{"action": "notify.notify"}]),
               frozenset({"1712345678901"})), [])
check("going through the notification script is not direct output",
      ac.check(conforming(actions=[{"action": "script.home_notify",
                                    "data": {"event_type": "x"}}])), [])

# --- several violations, in the documented order -----------------------------
check("violations come in the documented order",
      ac.check({"alias": "nothing", "triggers": [{"platform": "state"}],
                "actions": [{"action": "notify.notify"}, DEVICE_ACTION]}),
      ["missing_id", "missing_mode", "alias_format", "description_labels",
       "legacy_platform", "device_action", "direct_human_output"])

# --- the command line ----------------------------------------------------------
# Home Assistant tags must load as strings, not stop the check.
AUTOMATIONS = """\
- id: light_example_turn_on
  alias: Lumière - Allumer à l'arrivée
  description: |-
    Quoi : allume la lumière.
    Quand : quelqu'un arrive.
    Modèle : aucun.
    Repli : —
    Vers Persona : rien.
  mode: single
  triggers:
    - trigger: state
      entity_id: person.resident
      to: home
  actions:
    - action: light.turn_on
      target:
        entity_id: light.example
      data:
        brightness: !secret example_brightness
- id: legacy_example
  alias: Old one
  trigger:
    - platform: state
      entity_id: !input example_entity
  action:
    - service: notify.notify
- id: 1712345678901
  alias: Lumière - Éteindre
  description: |-
    Quoi : éteint.
    Quand : départ.
    Modèle : aucun.
    Repli : —
    Vers Persona : rien.
  mode: single
  triggers: []
  actions: []
- alias: Lumière - Sans identifiant
  mode: single
"""


def run(*args):
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "automations.yaml"
        path.write_text(AUTOMATIONS, encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(TOOL), str(path), *args],
            capture_output=True, text=True, check=False)
    return result.returncode, result.stdout.splitlines()


code, lines = run("--ids", "light_example_turn_on")
check("test_cli_ids_filter: a conforming selection exits 0", code, 0)
check("test_cli_ids_filter: and prints nothing", lines, [])

code, lines = run()
check("the whole file exits 1", code, 1)
# An automation without an id is named by its position: never by its alias,
# which is house text and may hold a colon that would break `cut -d:`.
check("one `id: code` line per violation", lines,
      ["legacy_example: missing_mode", "legacy_example: alias_format",
       "legacy_example: description_labels",
       "legacy_example: legacy_platform",
       "legacy_example: direct_human_output",
       "#4: missing_id", "#4: description_labels"])

code, lines = run("--ids", "1712345678901")
check("--ids selects a numeric id", (code, lines), (0, []))

code, lines = run("--ids", "light_example_turn_on,no_such_id")
check("an unknown id in --ids is reported, not ignored", (code, lines),
      (1, ["no_such_id: unknown_id"]))

code, lines = run("--allow-text", "legacy_example", "--ids", "legacy_example")
check("--allow-text lifts direct_human_output only",
      "legacy_example: direct_human_output" in lines, False)

check("the tool stays under 500 lines",
      len(TOOL.read_text().splitlines()) <= 500, True)

if failures:
    print("\n".join(failures))
    sys.exit(1)
print("test_automation_conventions: OK")
