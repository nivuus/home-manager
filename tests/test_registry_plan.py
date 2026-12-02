#!/usr/bin/env python3
"""Does the registry plan write exactly the differences, and nothing else?

tools/registry_plan.py turns a table (automation id -> category, labels,
icon, area) and the registries Home Assistant lists into the changes to make.
tools/ha_registry_apply.py only transports them; it is driven here through a
stand-in connection, so no Home Assistant and no network are needed.

Run: python3 tests/test_registry_plan.py
"""
import asyncio
import contextlib
import io
import pathlib
import sys
import tempfile

sys.dont_write_bytecode = True

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))

import ha_registry_apply as transport  # noqa: E402
import registry_plan as rp  # noqa: E402

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


def entity(unique_id, entity_id=None, **fields):
    """An automation entry as config/entity_registry/list returns it."""
    entry = {"entity_id": entity_id or f"automation.{unique_id}",
             "platform": "automation", "unique_id": unique_id,
             "categories": {}, "labels": [], "icon": None, "area_id": None}
    entry.update(fields)
    return entry


CATEGORIES = {"Lumière": "cat_light"}
LABELS = {"llm": "llm", "safety": "safety"}
AREAS = {"Example room": "example_room"}


def run_plan(table, ids, entities, **kwargs):
    return rp.plan(table, ids, entities, CATEGORIES, LABELS, AREAS, **kwargs)


# --- creations -----------------------------------------------------------
result = run_plan({"light_example": {"category": "Climat", "labels": ["new"]}},
                  {"light_example"}, [entity("light_example")])
check("an absent category is created", result.create_categories, ["Climat"])
check("an absent label is created", result.create_labels, ["new"])
check("a category created once even when several rows name it",
      run_plan({"a": {"category": "Climat"}, "b": {"category": "Climat"}},
               {"a", "b"}, [entity("a"), entity("b")]).create_categories,
      ["Climat"])
check("an existing category is not created",
      run_plan({"a": {"category": "Lumière"}}, {"a"},
               [entity("a")]).create_categories, [])

# --- no change, no update ----------------------------------------------------
unchanged = run_plan(
    {"a": {"category": "Lumière", "labels": ["safety", "llm"],
           "icon": "mdi:lightbulb", "area": "Example room"}},
    {"a"},
    [entity("a", categories={"automation": "cat_light"},
            labels=["llm", "safety"], icon="mdi:lightbulb", area_id="example_room")])
check("an unchanged row produces no update (labels compared as a set)",
      unchanged.updates, [])
check("and is a plan with nothing to do", unchanged.is_empty(), True)

check("a label already set produces no update",
      run_plan({"a": {"labels": ["llm"]}}, {"a"},
               [entity("a", labels=["llm"])]).updates, [])

# --- an update carries only what differs ---------------------------------------
check("a different icon updates the icon alone",
      run_plan({"a": {"category": "Lumière", "icon": "mdi:lamp"}}, {"a"},
               [entity("a", categories={"automation": "cat_light"},
                       icon="mdi:lightbulb")]).updates,
      [{"entity_id": "automation.a", "icon": "mdi:lamp"}])
check("a missing category is set in the automation scope",
      run_plan({"a": {"category": "Lumière"}}, {"a"}, [entity("a")]).updates,
      [{"entity_id": "automation.a",
        "categories": {"automation": "cat_light"}}])
check("labels are set as a whole, sorted",
      run_plan({"a": {"labels": ["safety", "llm"]}}, {"a"},
               [entity("a", labels=["llm"])]).updates,
      [{"entity_id": "automation.a", "labels": ["llm", "safety"]}])
check("an area is set by its id",
      run_plan({"a": {"area": "Example room"}}, {"a"}, [entity("a")]).updates,
      [{"entity_id": "automation.a", "area_id": "example_room"}])
check("a field the row leaves out is left alone",
      run_plan({"a": {}}, {"a"},
               [entity("a", icon="mdi:x", labels=["llm"])]).updates, [])
check("a field set to null is cleared",
      run_plan({"a": {"icon": None, "category": None}}, {"a"},
               [entity("a", icon="mdi:x",
                       categories={"automation": "cat_light"})]).updates,
      [{"entity_id": "automation.a", "categories": {"automation": None},
        "icon": None}])
check("a category to be created is named, pending its id",
      run_plan({"a": {"category": "Climat"}}, {"a"}, [entity("a")]).updates,
      [{"entity_id": "automation.a",
        "categories": {"automation": rp.PENDING + "Climat"}}])

# --- orphans -------------------------------------------------------------------
orphaned = run_plan({}, {"a"}, [entity("a"), entity("gone"),
                                entity("x", entity_id="light.x",
                                       platform="hue")])
check("test: an automation entity whose id left the file is an orphan",
      orphaned.orphans, ["automation.gone"])
check("an orphan is not live: an automation another file loads is kept",
      run_plan({}, {"a"}, [entity("a"), entity("from_package")],
               loaded={"automation.from_package"}).orphans, [])
# A disabled entity has no state, so it is never in `loaded`; removing its
# entry would bring a package automation back enabled at the next reload.
check("a disabled automation is never an orphan",
      run_plan({}, {"a"}, [entity("a"),
                           entity("off_in_package", disabled_by="user")],
               loaded={"automation.a"}).orphans, [])
check("an unloaded one is still an orphan",
      run_plan({}, {"a"}, [entity("a"), entity("gone")],
               loaded={"automation.a"}).orphans, ["automation.gone"])
# UI-created automations have numeric ids: YAML reads them as ints, the
# registry stores text. Compared as given, every one would be pruned.
check("a numeric id is not mistaken for an orphan",
      run_plan({1712345678901: {"icon": "mdi:x"}}, {1712345678901},
               [entity("1712345678901")]).orphans, [])
check("and its row applies",
      run_plan({1712345678901: {"icon": "mdi:x"}}, {1712345678901},
               [entity("1712345678901")]).updates,
      [{"entity_id": "automation.1712345678901", "icon": "mdi:x"}])

# --- refusals ------------------------------------------------------------------
check("a table id absent from the file is an error",
      run_plan({"ghost": {"icon": "mdi:x"}}, {"a"}, [entity("a")]).errors,
      ["ghost: in the table, not in the automations file"])
check("a file id absent from the table is an error only when strict",
      (run_plan({}, {"a"}, [entity("a")]).errors,
       run_plan({}, {"a"}, [entity("a")], strict=True).errors),
      ([], ["a: in the automations file, not in the table"]))
check("an unknown area is an error, never created",
      run_plan({"a": {"area": "Grenier"}}, {"a"}, [entity("a")]).errors,
      ["a: unknown area 'Grenier'"])
check("an automation without a registry entry is an error",
      run_plan({"a": {"icon": "mdi:x"}}, {"a"}, []).errors,
      ["a: no registry entry (reload automations first)"])
check("an unknown key in a row is an error",
      run_plan({"a": {"colour": "red"}}, {"a"}, [entity("a")]).errors,
      ["a: unknown key 'colour'"])

# --- the commands ---------------------------------------------------------------
pending = run_plan({"a": {"category": "Climat", "labels": ["new"]}}, {"a"},
                   [entity("a"), entity("gone")])
check("creations name the automation scope",
      rp.create_commands(pending),
      [{"type": "config/category_registry/create", "scope": "automation",
        "name": "Climat"},
       {"type": "config/label_registry/create", "name": "new"}])
try:
    rp.update_commands(pending, prune_orphans=False)
    refused = False
except ValueError:
    refused = True
check("an update naming a category not yet created is refused", refused, True)

ready = run_plan({"a": {"icon": "mdi:x"}}, {"a"},
                 [entity("a"), entity("gone")])
check("updates and removals",
      rp.update_commands(ready, prune_orphans=True),
      [{"type": "config/entity_registry/update", "entity_id": "automation.a",
        "icon": "mdi:x"},
       {"type": "config/entity_registry/remove",
        "entity_id": "automation.gone"}])
check("orphans are only removed when asked",
      [c["type"] for c in rp.update_commands(ready, prune_orphans=False)],
      ["config/entity_registry/update"])


# --- the transport, against a stand-in connection -------------------------------
class FakeHomeAssistant:
    """Answers the list commands from in-memory registries; records writes."""

    def __init__(self, entities, states):
        self.entities = entities
        self.states = states
        self.categories = []
        self.labels = []
        self.sent = []

    async def __call__(self, message):
        self.sent.append(message)
        kind = message["type"]
        if kind == "config/entity_registry/list":
            return self.entities
        if kind == "config/category_registry/list":
            return [{"category_id": f"c_{n}", "name": n}
                    for n in self.categories]
        if kind == "config/label_registry/list":
            return [{"label_id": n, "name": n} for n in self.labels]
        if kind == "config/area_registry/list":
            return [{"area_id": "example_room", "name": "Example room"}]
        if kind == "get_states":
            return self.states
        if kind == "config/category_registry/create":
            self.categories.append(message["name"])
            return {"category_id": f"c_{message['name']}"}
        if kind == "config/label_registry/create":
            self.labels.append(message["name"])
            return {"label_id": message["name"]}
        if kind == "config/entity_registry/update":
            entry = next(e for e in self.entities
                         if e["entity_id"] == message["entity_id"])
            if "categories" in message:
                entry["categories"].update(message["categories"])
            for key in ("labels", "icon", "area_id"):
                if key in message:
                    entry[key] = message[key]
            return {}
        if kind == "config/entity_registry/remove":
            self.entities = [e for e in self.entities
                             if e["entity_id"] != message["entity_id"]]
            return None
        raise AssertionError(kind)

    def writes(self):
        return [m["type"] for m in self.sent
                if not m["type"].endswith("/list") and m["type"] != "get_states"]


TABLE = """\
a:
  category: Climat
  labels: [safety]
  icon: mdi:thermometer
  area: Example room
"""
AUTOMATIONS = "- id: a\n  alias: X - Y\n"


def drive(fake, *flags):
    with tempfile.TemporaryDirectory() as tmp:
        table = pathlib.Path(tmp) / "table.yaml"
        automations = pathlib.Path(tmp) / "automations.yaml"
        table.write_text(TABLE, encoding="utf-8")
        automations.write_text(AUTOMATIONS, encoding="utf-8")
        argv = ["--table", str(table), "--automations", str(automations),
                *flags]
        with contextlib.redirect_stdout(io.StringIO()):
            return asyncio.run(transport.run(transport.parse(argv), fake))


def fresh():
    return FakeHomeAssistant(
        [entity("a"), entity("gone")],
        [{"entity_id": "automation.a", "attributes": {}},
         {"entity_id": "automation.gone", "attributes": {"restored": True}}])


fake = fresh()
code = drive(fake, "--prune-orphans")
check("without --apply nothing is written, even with --prune-orphans",
      (code, fake.writes()), (0, []))

fake = fresh()
code = drive(fake, "--apply", "--prune-orphans")
check("--apply creates, updates and prunes", (code, fake.writes()),
      (0, ["config/category_registry/create", "config/label_registry/create",
           "config/entity_registry/update", "config/entity_registry/remove"]))
fake.sent.clear()
code = drive(fake, "--apply", "--prune-orphans")
check("a second --apply writes nothing", (code, fake.writes()), (0, []))

fake = fresh()
fake.entities.append(entity("ghost_row"))
with tempfile.TemporaryDirectory() as tmp:
    table = pathlib.Path(tmp) / "table.yaml"
    automations = pathlib.Path(tmp) / "automations.yaml"
    table.write_text(TABLE + "ghost: {icon: mdi:x}\n", encoding="utf-8")
    automations.write_text(AUTOMATIONS, encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()) as shown:
        code = asyncio.run(transport.run(transport.parse(
            ["--table", str(table), "--automations", str(automations),
             "--apply"]), fake))
check("an error in the table stops --apply before any write",
      (code, fake.writes()), (1, []))
check("and says so", shown.getvalue().rstrip().endswith(
    "stopped on errors, nothing written"), True)

for tool in ("registry_plan.py", "ha_registry_apply.py"):
    check(f"{tool} stays under 500 lines",
          len((REPO / "tools" / tool).read_text().splitlines()) <= 500, True)

if failures:
    print("\n".join(failures))
    sys.exit(1)
print("test_registry_plan: OK")
