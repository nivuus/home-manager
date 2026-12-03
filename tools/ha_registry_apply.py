#!/usr/bin/env python3
"""Apply automation categories, labels, icons and areas from a table.

Usage (on the Home Assistant host, from a checkout of this repository):

    HA_TOKEN=... python3 tools/ha_registry_apply.py \\
        --table <config>/automation_registry.yaml \\
        --automations <config>/automations.yaml \\
        [--apply] [--prune-orphans] [--strict] [--url ws://127.0.0.1:8123/api/websocket]

Without ``--apply`` it prints the plan and writes nothing. With it, it
creates the missing categories and labels, lists the registries again, and
sends one ``config/entity_registry/update`` per entry that differs; run
twice, the second run has nothing to do. ``--prune-orphans`` also removes
the registry entries of automations that are neither in the file nor
loaded by Home Assistant. An error in the table stops it before any write.

The token is read from the ``HA_TOKEN`` environment variable, never from the
command line. The plan itself is computed by registry_plan.py; this module
only lists, prints and sends. aiohttp is imported only to connect, so the
transport can be driven by a stand-in connection in ``make test``.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from automation_conventions import automation_id, load  # noqa: E402
import registry_plan as rp  # noqa: E402

DEFAULT_URL = "ws://127.0.0.1:8123/api/websocket"


def parse(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--table", required=True)
    parser.add_argument("--automations", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--prune-orphans", action="store_true")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--url", default=DEFAULT_URL)
    return parser.parse_args(argv)


async def _current_plan(args, send, table: dict, ids: set) -> rp.Plan:
    """List every registry and plan against what they hold now."""
    entities = await send({"type": "config/entity_registry/list"})
    categories = await send({"type": "config/category_registry/list",
                             "scope": rp.SCOPE})
    labels = await send({"type": "config/label_registry/list"})
    areas = await send({"type": "config/area_registry/list"})
    states = await send({"type": "get_states"})
    # An automation Home Assistant runs now, from whatever file, is not an
    # orphan. A restored state is the registry's ghost of one that is gone.
    loaded = {state["entity_id"] for state in states
              if state["entity_id"].startswith("automation.")
              and not (state.get("attributes") or {}).get("restored")}
    return rp.plan(
        table, ids, entities,
        {c["name"]: c["category_id"] for c in categories},
        {label["name"]: label["label_id"] for label in labels},
        {a["name"]: a["area_id"] for a in areas},
        strict=args.strict, loaded=loaded)


def _show(result: rp.Plan, args) -> None:
    for name in result.create_categories:
        print(f"create category: {name}")
    for name in result.create_labels:
        print(f"create label: {name}")
    for update in result.updates:
        fields = ", ".join(f"{k}={v!r}" for k, v in update.items()
                           if k != "entity_id")
        print(f"update {update['entity_id']}: {fields}")
    verb = "remove orphan" if args.prune_orphans else "orphan (kept)"
    for entity_id in result.orphans:
        print(f"{verb}: {entity_id}")
    for error in result.errors:
        print(f"error: {error}")
    print(f"plan: {len(result.create_categories)} categories, "
          f"{len(result.create_labels)} labels, {len(result.updates)} "
          f"updates, {len(result.orphans)} orphans, {len(result.errors)} "
          f"errors; {_outcome(result, args)}")


def _outcome(result: rp.Plan, args) -> str:
    if result.errors:
        return "stopped on errors, nothing written"
    return "applying" if args.apply else "dry run, nothing written"


async def run(args: argparse.Namespace, send) -> int:
    """Plan, print, and write only with --apply. ``send`` returns a result."""
    with open(args.table, encoding="utf-8") as handle:
        table = yaml.safe_load(handle) or {}
    ids = {automation_id(a) for a in load(args.automations)
           if isinstance(a, dict) and automation_id(a)}

    result = await _current_plan(args, send, table, ids)
    _show(result, args)
    if result.errors:
        return 1
    if not args.apply:
        return 0

    for command in rp.create_commands(result):
        await send(command)
    if result.create_categories or result.create_labels:
        result = await _current_plan(args, send, table, ids)
        if result.errors:
            _show(result, args)
            return 1
    for command in rp.update_commands(result, prune_orphans=args.prune_orphans):
        await send(command)
    return 0


async def _connected(args: argparse.Namespace, token: str) -> int:
    import aiohttp  # only here: make test drives run() without it

    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(args.url, max_msg_size=0) as socket:
            await socket.receive_json()  # auth_required
            await socket.send_json({"type": "auth", "access_token": token})
            answer = await socket.receive_json()
            if answer.get("type") != "auth_ok":
                print("error: authentication refused", file=sys.stderr)
                return 2
            counter = 0

            async def send(message: dict):
                nonlocal counter
                counter += 1
                await socket.send_json({"id": counter, **message})
                while True:
                    reply = await socket.receive_json()
                    if reply.get("id") == counter and reply["type"] == "result":
                        break
                if not reply.get("success"):
                    raise RuntimeError(
                        f"{message['type']} refused: {reply.get('error')}")
                return reply.get("result")

            return await run(args, send)


def main(argv: list[str] | None = None) -> int:
    args = parse(argv)
    token = os.environ.get("HA_TOKEN", "").strip()
    if not token:
        print("error: HA_TOKEN is not set", file=sys.stderr)
        return 2
    return asyncio.run(_connected(args, token))


if __name__ == "__main__":
    sys.exit(main())
