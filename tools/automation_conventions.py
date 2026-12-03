#!/usr/bin/env python3
"""Check Home Assistant automations against the house conventions.

Usage:
    automation_conventions.py <automations.yaml> [--ids id1,id2]
                              [--allow-text id1,id2]

Prints one ``<id>: <code>`` line per violation and exits 1 when there is
any, 0 otherwise. ``--ids`` restricts the check to the automations already
migrated; an id it names that the file does not hold is reported as
``unknown_id``. ``--allow-text`` names automations allowed to send text to a
human or a persona directly (the notification script's own plumbing).

The check knows no entity of any house: it reads the structure only. Codes,
in the order they are reported:

* ``missing_id``, ``missing_alias``, ``missing_mode``;
* ``alias_format`` — the alias reads ``Domain - Object``;
* ``description_labels`` — the description holds the five labelled lines;
* ``legacy_platform`` — a trigger still written with ``platform:``;
* ``device_action`` — an action addressed by ``device_id``;
* ``direct_human_output`` — text sent straight to a human or a persona
  instead of going through the notification script.

Python 3 and PyYAML only, like the rest of the test tooling.
"""
from __future__ import annotations

import argparse
import re
import sys

import yaml

ALIAS_FORMAT = re.compile(r"^\S.* - \S.*$")

# A space, a no-break space or a narrow no-break space before the colon: the
# three are what French typography puts there, and an editor may type any.
_COLON = r"[   ]:"
# The five lines of a description. The last one names the persona the facts
# go to; which persona is a fact of the house, so any recipient is accepted.
DESCRIPTION_LABELS = tuple(
    re.compile(rf"^{label}{_COLON}", re.MULTILINE)
    for label in ("Quoi", "Quand", "Modèle", "Repli", r"Vers [^\s:][^:\n]*?")
)

# Actions that put text in front of a human or a persona directly.
HUMAN_OUTPUT_ACTIONS = frozenset({
    "persistent_notification.create",
    "conversation.process",
    "personas_home.send_event",
})
HUMAN_OUTPUT_DOMAINS = ("notify.",)

# Keys under which an action holds nested actions.
NESTED_ACTION_KEYS = ("sequence", "then", "else", "default", "parallel")


def _nodes(tree):
    """Every mapping in an action tree, depth first."""
    if isinstance(tree, dict):
        yield tree
        for value in tree.values():
            yield from _nodes(value)
    elif isinstance(tree, list):
        for item in tree:
            yield from _nodes(item)


def _actions(automation: dict):
    """The action tree, under the current key or the legacy one."""
    return automation.get("actions", automation.get("action")) or []


def _triggers(automation: dict) -> list:
    """Every trigger: the automation's own, and those it waits for."""
    found = list(automation.get("triggers", automation.get("trigger")) or [])
    for node in _nodes(_actions(automation)):
        waited = node.get("wait_for_trigger")
        if isinstance(waited, list):
            found.extend(waited)
        elif isinstance(waited, dict):
            found.append(waited)
    return found


def _is_device_action(node: dict) -> bool:
    """A device action, as opposed to a device condition or trigger."""
    if "device_id" not in node or "type" not in node:
        return False
    return not any(key in node for key in ("condition", "trigger", "platform"))


def _is_human_output(node: dict) -> bool:
    action = node.get("action", node.get("service"))
    if not isinstance(action, str):
        return False
    return action in HUMAN_OUTPUT_ACTIONS or action.startswith(
        HUMAN_OUTPUT_DOMAINS)


def _has_labels(description) -> bool:
    if not isinstance(description, str):
        return False
    return all(label.search(description) for label in DESCRIPTION_LABELS)


def automation_id(automation: dict) -> str:
    """The id as text: UI-created automations have ids YAML reads as ints."""
    value = automation.get("id")
    return "" if value is None else str(value).strip()


def check(automation: dict,
          allow_text_actions: frozenset[str] = frozenset()) -> list[str]:
    """The conventions this automation breaks, in the documented order."""
    violations = []
    if not automation_id(automation):
        violations.append("missing_id")
    alias = automation.get("alias")
    if not (isinstance(alias, str) and alias.strip()):
        violations.append("missing_alias")
    if not automation.get("mode"):
        violations.append("missing_mode")
    if isinstance(alias, str) and alias.strip() and not ALIAS_FORMAT.match(
            alias):
        violations.append("alias_format")
    if not _has_labels(automation.get("description")):
        violations.append("description_labels")
    if any(isinstance(t, dict) and "platform" in t
           for t in _triggers(automation)):
        violations.append("legacy_platform")
    nodes = list(_nodes(_actions(automation)))
    if any(_is_device_action(node) for node in nodes):
        violations.append("device_action")
    if (automation_id(automation) not in allow_text_actions
            and any(_is_human_output(node) for node in nodes)):
        violations.append("direct_human_output")
    return violations


class _HomeAssistantLoader(yaml.SafeLoader):
    """A safe loader that reads Home Assistant's own tags as plain text.

    ``!secret``, ``!include``, ``!input`` and friends are resolved by Home
    Assistant, not here: the check needs the structure around them, not
    their value.
    """


def _tag_as_text(loader, _suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_mapping(node, deep=True)


_HomeAssistantLoader.add_multi_constructor("!", _tag_as_text)


def load(path: str) -> list:
    with open(path, encoding="utf-8") as handle:
        data = yaml.load(handle, Loader=_HomeAssistantLoader)  # noqa: S506
    return data if isinstance(data, list) else []


def _names(value: str | None) -> list[str]:
    return [name.strip() for name in (value or "").split(",") if name.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("automations")
    parser.add_argument("--ids", help="comma-separated ids to check")
    parser.add_argument("--allow-text",
                        help="comma-separated ids allowed to send text")
    args = parser.parse_args(argv)

    automations = load(args.automations)
    allowed = frozenset(_names(args.allow_text))
    wanted = _names(args.ids)
    lines = []
    seen = set()
    for index, automation in enumerate(automations, start=1):
        if not isinstance(automation, dict):
            continue
        name = automation_id(automation)
        seen.add(name)
        if wanted and name not in wanted:
            continue
        label = name or f"#{index}"
        lines.extend(f"{label}: {code}"
                     for code in check(automation, allowed))
    lines.extend(f"{name}: unknown_id" for name in wanted if name not in seen)
    for line in lines:
        print(line)
    return 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main())
