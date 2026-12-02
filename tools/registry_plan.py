"""The registry changes a table of automation metadata calls for.

Home Assistant's automation YAML holds no icon, category, label or area:
those live in the entity registry. A table kept next to automations.yaml
gives them per automation id::

    light_example_turn_on:
      category: Lighting      # one, in the automation scope, by name
      labels: [llm, safety]  # by name, the whole set
      icon: mdi:lightbulb
      area: Example room      # by name; areas are never created

A key a row leaves out is left alone; a key set to null is cleared.

Pure functions, no Home Assistant and no network: ha_registry_apply.py
lists the registries, calls plan(), and sends what the command builders
return. Ids are compared as text throughout: automations created in the UI
have numeric ids, which YAML reads as ints while the registry stores text.
"""
from __future__ import annotations

from dataclasses import dataclass, field

SCOPE = "automation"
ROW_KEYS = ("category", "labels", "icon", "area")

# Prefix of a category or label id that does not exist yet. A dry run shows
# it; update_commands() refuses it, so an apply must create, re-list and
# plan again before it updates anything.
PENDING = "pending:"


@dataclass
class Plan:
    create_categories: list[str] = field(default_factory=list)
    create_labels: list[str] = field(default_factory=list)
    updates: list[dict] = field(default_factory=list)
    orphans: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def is_empty(self) -> bool:
        """Nothing to create, update or remove."""
        return not (self.create_categories or self.create_labels
                    or self.updates or self.orphans)


def _text(value) -> str:
    return "" if value is None else str(value)


def _automation_entries(entities: list[dict]) -> list[dict]:
    return [entry for entry in entities
            if entry.get("platform") == "automation"
            and _text(entry.get("entity_id")).startswith("automation.")]


def _resolve(name: str, known: dict[str, str]) -> str:
    return known.get(name, PENDING + name)


def _row_changes(row: dict, entry: dict, categories: dict, labels: dict,
                 areas: dict) -> tuple[dict, list[str]]:
    """The fields of one entry that differ from its row, and its errors."""
    changes: dict = {}
    errors: list[str] = []
    if "category" in row:
        wanted = (None if row["category"] is None
                  else _resolve(_text(row["category"]), categories))
        if (entry.get("categories") or {}).get(SCOPE) != wanted:
            changes["categories"] = {SCOPE: wanted}
    if "labels" in row:
        names = row["labels"] or []
        if not isinstance(names, list):
            errors.append("labels is not a list")
        else:
            wanted = sorted({_resolve(_text(n), labels) for n in names})
            if set(entry.get("labels") or []) != set(wanted):
                changes["labels"] = wanted
    if "icon" in row:
        wanted = None if row["icon"] is None else _text(row["icon"])
        if entry.get("icon") != wanted:
            changes["icon"] = wanted
    if "area" in row:
        if row["area"] is None:
            wanted = None
        elif _text(row["area"]) in areas:
            wanted = areas[_text(row["area"])]
        else:
            errors.append(f"unknown area {_text(row['area'])!r}")
            wanted = entry.get("area_id")
        if entry.get("area_id") != wanted:
            changes["area_id"] = wanted
    return changes, errors


def _names_to_create(table: dict, key: str, known: dict) -> list[str]:
    """Names the table uses under ``key`` that the registry lacks, in order."""
    found: list[str] = []
    for row in table.values():
        if not isinstance(row, dict) or row.get(key) is None:
            continue
        values = row[key] if isinstance(row[key], list) else [row[key]]
        for value in values:
            name = _text(value)
            if name not in known and name not in found:
                found.append(name)
    return found


def plan(table: dict, automation_ids: set, entities: list[dict],
         categories: dict[str, str], labels: dict[str, str],
         areas: dict[str, str], *, strict: bool = False,
         loaded: set[str] | None = None) -> Plan:
    """The changes that bring the registry in line with the table.

    ``categories``, ``labels`` and ``areas`` map a name to its id.
    ``loaded`` is the set of automation entities Home Assistant currently
    runs, whatever file defines them: an entity in it is never an orphan,
    because automations.yaml is not the only place automations come from.
    A disabled entry is never an orphan either: it has no state to judge by.
    """
    rows = {_text(key): ({} if row is None else row)
            for key, row in (table or {}).items()}
    ids = {_text(value) for value in automation_ids}
    by_unique_id = {_text(entry.get("unique_id")): entry
                    for entry in _automation_entries(entities)}
    result = Plan(
        create_categories=_names_to_create(rows, "category", categories),
        create_labels=_names_to_create(rows, "labels", labels),
    )

    for automation_id, row in rows.items():
        if automation_id not in ids:
            result.errors.append(
                f"{automation_id}: in the table, not in the automations file")
            continue
        if not isinstance(row, dict):
            result.errors.append(f"{automation_id}: row is not a mapping")
            continue
        unknown = [key for key in row if key not in ROW_KEYS]
        if unknown:
            result.errors.extend(f"{automation_id}: unknown key {key!r}"
                                 for key in unknown)
            continue
        entry = by_unique_id.get(automation_id)
        if entry is None:
            result.errors.append(f"{automation_id}: no registry entry "
                                 "(reload automations first)")
            continue
        changes, errors = _row_changes(row, entry, categories, labels, areas)
        result.errors.extend(f"{automation_id}: {e}" for e in errors)
        if changes:
            result.updates.append({"entity_id": entry["entity_id"], **changes})

    if strict:
        result.errors.extend(
            f"{automation_id}: in the automations file, not in the table"
            for automation_id in sorted(ids - set(rows)))

    result.orphans = sorted(
        entry["entity_id"] for unique_id, entry in by_unique_id.items()
        if unique_id not in ids
        # A disabled entity has no state, so it is never "loaded": removing
        # its entry would bring it back enabled at the next reload.
        and not entry.get("disabled_by")
        and (loaded is None or entry["entity_id"] not in loaded))
    return result


def create_commands(result: Plan) -> list[dict]:
    """The WebSocket commands that create the missing categories and labels."""
    return [
        *({"type": "config/category_registry/create", "scope": SCOPE,
           "name": name} for name in result.create_categories),
        *({"type": "config/label_registry/create", "name": name}
          for name in result.create_labels),
    ]


def _pending(update: dict) -> bool:
    values = [*(update.get("categories") or {}).values(),
              *(update.get("labels") or [])]
    return any(isinstance(v, str) and v.startswith(PENDING) for v in values)


def update_commands(result: Plan, *, prune_orphans: bool) -> list[dict]:
    """The WebSocket commands that update entries and remove orphans.

    Raises ValueError if an update still names a category or label that
    does not exist: the caller must create them and plan again first.
    """
    if any(_pending(update) for update in result.updates):
        raise ValueError("create the categories and labels, then plan again")
    commands = [{"type": "config/entity_registry/update", **update}
                for update in result.updates]
    if prune_orphans:
        commands.extend({"type": "config/entity_registry/remove",
                         "entity_id": entity_id}
                        for entity_id in result.orphans)
    return commands
