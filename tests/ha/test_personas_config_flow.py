"""personas_home's forms with no conversation URL, inside a running Home Assistant.

The conversation channel is optional: an entry without its URL loads no
conversation entity, and its event and feedback channels still work. These
tests drive the real config and options flows against a stand-in webhook on a
loopback port; nothing here reaches a studio or Bleuenn.
"""
from __future__ import annotations

import pytest
from aiohttp import web

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.personas_home.const import (
    CONF_EVENT_URL,
    CONF_FEEDBACK_URL,
    CONF_URL,
    DOMAIN,
)


class FakeWebhooks:
    """A studio and a complete-endpoint webhook host on one loopback port."""

    def __init__(self) -> None:
        self.base = ""
        self.paths: list[str] = []

    async def handle(self, request: web.Request) -> web.Response:
        self.paths.append(request.path)
        return web.Response(status=202)


@pytest.fixture
async def webhooks(socket_enabled: None, unused_tcp_port_factory) -> FakeWebhooks:
    fake = FakeWebhooks()
    app = web.Application()
    app.router.add_post("/webhook/{persona}", fake.handle)
    app.router.add_post("/h/{secret}", fake.handle)
    runner = web.AppRunner(app)
    await runner.setup()
    port = unused_tcp_port_factory()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    fake.base = f"http://127.0.0.1:{port}"
    yield fake
    await runner.cleanup()


def conversation_entities(hass: HomeAssistant, entry_id: str) -> list[str]:
    registry = er.async_get(hass)
    return [
        e.entity_id
        for e in er.async_entries_for_config_entry(registry, entry_id)
        if e.domain == "conversation"
    ]


async def submit_user_form(hass: HomeAssistant, answers: dict):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "user"
    # The frontend leaves a cleared optional field out of the answer.
    return await hass.config_entries.flow.async_configure(result["flow_id"], answers)


async def test_an_entry_without_conversation_url_saves_and_loads_no_entity(
    hass: HomeAssistant, webhooks: FakeWebhooks
) -> None:
    result = await submit_user_form(hass, {
        CONF_EVENT_URL: f"{webhooks.base}/h/event-secret",
        CONF_FEEDBACK_URL: f"{webhooks.base}/h/feedback-secret",
    })
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_URL] == ""
    # Only the two channels that exist were probed, each at its own endpoint.
    assert sorted(webhooks.paths) == ["/h/event-secret", "/h/feedback-secret"]

    await hass.async_block_till_done()
    entry = result["result"]
    assert entry.state.value == "loaded"
    assert conversation_entities(hass, entry.entry_id) == []
    assert hass.states.async_entity_ids("conversation") == []
    assert hass.services.has_service(DOMAIN, "send_event")
    assert hass.services.has_service(DOMAIN, "send_feedback")


async def test_no_url_at_all_is_refused_on_the_two_channels_that_need_one(
    hass: HomeAssistant, webhooks: FakeWebhooks
) -> None:
    result = await submit_user_form(hass, {})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {
        CONF_EVENT_URL: "url_required",
        CONF_FEEDBACK_URL: "url_required",
    }
    assert webhooks.paths == []


async def test_emptying_the_conversation_url_in_options_removes_the_entity_and_back(
    hass: HomeAssistant, webhooks: FakeWebhooks
) -> None:
    # A real Home Assistant always runs its core integration; the conversation
    # platform reads the exposed-entities store it creates.
    assert await async_setup_component(hass, "homeassistant", {})
    result = await submit_user_form(hass, {
        CONF_URL: webhooks.base,
        CONF_EVENT_URL: f"{webhooks.base}/h/event-secret",
        CONF_FEEDBACK_URL: f"{webhooks.base}/h/feedback-secret",
    })
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    entry = result["result"]
    [entity_id] = conversation_entities(hass, entry.entry_id)
    assert hass.states.get(entity_id) is not None

    async def options(answers: dict):
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        assert flow["type"] is FlowResultType.FORM and flow["step_id"] == "init"
        done = await hass.config_entries.options.async_configure(flow["flow_id"], answers)
        await hass.async_block_till_done()
        return done

    # Cleared in the form: the field is absent from the answer.
    done = await options({
        CONF_EVENT_URL: f"{webhooks.base}/h/event-secret",
        CONF_FEEDBACK_URL: f"{webhooks.base}/h/feedback-secret",
    })
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert done["data"][CONF_URL] == ""
    assert entry.state.value == "loaded"
    assert conversation_entities(hass, entry.entry_id) == []
    assert hass.states.get(entity_id) is None

    # Setting it again brings back the same entity id.
    done = await options({
        CONF_URL: webhooks.base,
        CONF_EVENT_URL: f"{webhooks.base}/h/event-secret",
        CONF_FEEDBACK_URL: f"{webhooks.base}/h/feedback-secret",
    })
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert conversation_entities(hass, entry.entry_id) == [entity_id]
    assert hass.states.get(entity_id) is not None
