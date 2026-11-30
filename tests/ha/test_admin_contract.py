"""What Home Assistant itself guarantees, and nivuus_wizard relies on.

The agent's APT and Docker `update` entities stay plain MQTT entities, driven
by Home Assistant's native update card, and the broker still lets Home
Assistant publish their install commands. That is safe only because Home
Assistant refuses `update.install` (and `update.skip`) to a user who is not an
administrator, and refuses `mqtt.publish` to that user as well: no Home
Assistant user but an administrator can make Home Assistant publish an install
command. These tests pin that down against the Home Assistant release the
suite runs, so an upgrade that relaxes either check fails here instead of
silently reopening the hole.

They characterise Home Assistant, not this repository: they pass on the code
before and after the change that relies on them.
"""
from __future__ import annotations

from typing import Any

import pytest

from homeassistant.components.update import UpdateEntity, UpdateEntityFeature
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.setup import async_setup_component

from pytest_homeassistant.common import MockPlatform, mock_platform


class AgentUpdate(UpdateEntity):
    """Stands for the agent's MQTT update entity: installs by publishing a command."""

    _attr_supported_features = UpdateEntityFeature.INSTALL
    _attr_installed_version = "1.0"
    _attr_latest_version = "1.1"
    _attr_name = "System APT"
    _attr_unique_id = "apt"

    def __init__(self) -> None:
        self.installs: list[Any] = []

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        self.installs.append(version)


@pytest.fixture
async def update_entity(hass: HomeAssistant) -> AgentUpdate:
    entity = AgentUpdate()

    async def setup_platform(hass, config, async_add_entities: AddEntitiesCallback, discovery_info=None) -> None:
        async_add_entities([entity])

    mock_platform(hass, "test.update", MockPlatform(async_setup_platform=setup_platform))
    assert await async_setup_component(hass, "update", {"update": {"platform": "test"}})
    await hass.async_block_till_done()
    return entity


async def install(hass: HomeAssistant, user) -> None:
    await hass.services.async_call(
        "update", "install", {"entity_id": "update.system_apt"}, blocking=True,
        context=Context(user_id=user.id),
    )


async def test_update_install_is_refused_to_a_user_who_is_not_an_administrator(
    hass, update_entity, hass_read_only_user
) -> None:
    with pytest.raises(Unauthorized):
        await install(hass, hass_read_only_user)
    assert update_entity.installs == []


async def test_update_install_is_refused_to_an_ordinary_household_account(hass, update_entity) -> None:
    await hass.auth.async_create_user("Owner", group_ids=["system-admin"])
    user = await hass.auth.async_create_user("Tablet", group_ids=["system-users"])
    with pytest.raises(Unauthorized):
        await install(hass, user)
    assert update_entity.installs == []


async def test_update_install_runs_for_an_administrator(hass, update_entity, hass_admin_user) -> None:
    await install(hass, hass_admin_user)
    assert update_entity.installs == [None]


async def test_update_skip_is_refused_to_a_user_who_is_not_an_administrator(
    hass, update_entity, hass_read_only_user
) -> None:
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            "update", "skip", {"entity_id": "update.system_apt"}, blocking=True,
            context=Context(user_id=hass_read_only_user.id),
        )


# The mocked MQTT client keeps its housekeeping timer (mqtt/client.py,
# _async_start_misc_periodic) scheduled past the test, unloaded or not: Home
# Assistant's own marker for a timer that belongs to the integration under test.
@pytest.mark.parametrize("expected_lingering_timers", [True])
async def test_mqtt_publish_is_refused_to_a_user_who_is_not_an_administrator(
    hass, mqtt_mock, hass_read_only_user
) -> None:
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            "mqtt", "publish",
            {"topic": "system_agent/nivuus/apt_updates/apt/command", "payload": "INSTALL"},
            blocking=True, context=Context(user_id=hass_read_only_user.id),
        )
    mqtt_mock.async_publish.assert_not_called()
