"""Fixtures for the Home Assistant suite (nivuus_wizard, personas_home).

Unlike the other suites of this repository, this one needs Home Assistant and
its test helpers (pytest-homeassistant): see `make test-ha`. It loads the
integration from stack/config/custom_components, the tree the install hook
deploys, and talks to a stand-in agent on a loopback port. Nothing here can
reach a real agent, broker or Home Assistant.
"""
from __future__ import annotations

import json
import pathlib
import sys
from typing import Any

import pytest
from aiohttp import WSMsgType, web

from pytest_homeassistant.common import MockConfigEntry

CONFIG_DIR = pathlib.Path(__file__).resolve().parents[2] / "stack" / "config"
# Home Assistant finds custom integrations through the `custom_components`
# package, which a real install resolves from its configuration directory.
sys.path.insert(0, str(CONFIG_DIR))

from custom_components.nivuus_wizard.const import (  # noqa: E402
    CONF_WS_HOST,
    CONF_WS_PORT,
    CONF_WS_TOKEN,
    DOMAIN,
)

TOKEN = "test-token-not-a-secret"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load the integrations under custom_components/."""


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir: str) -> str:
    """A fresh configuration directory per test; the source tree is never written."""
    return hass_tmp_config_dir


class FakeAgent:
    """The agent's WebSocket session (nivuus/mqtt, sessionProtocol.ts), with canned answers."""

    def __init__(self) -> None:
        self.token = TOKEN
        self.port = 0
        # Every command received after a successful authentication.
        self.commands: list[dict[str, Any]] = []
        # (feature, action) -> the reply's data, or an Exception whose text is the reply's error.
        self.answers: dict[tuple[str, str], Any] = {("wizard", "get_state"): {"completed": False}}
        # What an admin action answers unless `answers` says otherwise.
        self.result: Any = {"ok": True}
        self.connections = 0

    def params(self) -> list[dict[str, Any]]:
        return [c["params"] for c in self.commands]

    async def handle(self, request: web.Request) -> web.WebSocketResponse:
        self.connections += 1
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"type": "auth_required", "message": "Authentication required."})
        auth = json.loads((await ws.receive()).data)
        if auth.get("type") != "auth" or auth.get("token") != self.token:
            await ws.send_json({"type": "auth_result", "success": False, "error": "Invalid token"})
            await ws.close(code=1008, message=b"Authentication failed")
            return ws
        await ws.send_json({"type": "auth_result", "success": True})
        await ws.send_json({"id": "welcome", "success": True, "data": {}})
        async for message in ws:
            if message.type != WSMsgType.TEXT:
                break
            command = json.loads(message.data)
            self.commands.append(command)
            key = (command["feature"], command["action"])
            if command["feature"] == "admin" and key not in self.answers:
                answer = self.result
            elif key in self.answers:
                answer = self.answers[key]
            else:
                answer = Exception(f"Unknown action: {command['action']} for feature {command['feature']}")
            if isinstance(answer, Exception):
                await ws.send_json({"id": command["id"], "success": False, "error": str(answer)})
            else:
                await ws.send_json({"id": command["id"], "success": True, "data": answer})
        return ws


@pytest.fixture
async def agent(socket_enabled: None, unused_tcp_port_factory) -> FakeAgent:
    """A stand-in agent listening on a loopback port."""
    fake = FakeAgent()
    app = web.Application()
    app.router.add_get("/", fake.handle)
    runner = web.AppRunner(app)
    await runner.setup()
    fake.port = unused_tcp_port_factory()
    site = web.TCPSite(runner, "127.0.0.1", fake.port)
    await site.start()
    yield fake
    await runner.cleanup()


@pytest.fixture
async def entry(hass, agent: FakeAgent) -> MockConfigEntry:
    """The integration set up against the stand-in agent."""
    config_entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_WS_HOST: "127.0.0.1", CONF_WS_PORT: agent.port, CONF_WS_TOKEN: TOKEN},
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry
