"""Tests for update detection, the update event and the notification blueprint."""
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.sa_cfs_fire_danger.const import CONF_DISTRICTS, DOMAIN, XML_URL
from custom_components.sa_cfs_fire_danger.coordinator import next_interval
from custom_components.sa_cfs_fire_danger.updates import find_updates, merge_baseline

SA = ZoneInfo("Australia/Adelaide")
EVENT = "event.sa_cfs_fire_danger_forecast_update"
BLUEPRINT = "blueprints/automation/sa_cfs_fire_danger/forecast_update.yaml"
TODAY = date(2026, 10, 5)
TOMORROW = date(2026, 10, 6)


@pytest.mark.parametrize(
    ("now", "minutes"),
    [
        ((9, 0), 60),
        ((15, 50), 40),
        ((16, 29), 1),
        ((16, 30), 5),
        ((17, 44), 5),
        ((17, 45), 60),
        ((23, 30), 60),
    ],
)
def test_polls_faster_when_cfs_updates(now, minutes):
    assert next_interval(datetime(2026, 10, 5, *now, tzinfo=SA)) == timedelta(minutes=minutes)


def _feed(rating="High", fire_ban=False, day=TOMORROW):
    return {
        "flinders": {
            "name": "Flinders",
            "days": {day: {"rating": rating, "fbi": 30, "fire_ban": fire_ban}},
        }
    }


def _updates(old, feed, today=TODAY):
    return find_updates(old, merge_baseline(old, feed, today), feed, ["flinders"], today)


def test_find_updates():
    old = merge_baseline({}, _feed(), TODAY)
    assert _updates(old, _feed()) == []

    (update,) = _updates(old, _feed("Extreme", True))
    assert update["fire_ban_issued"] is True
    assert update["forecast"][0]["day_number"] == 2
    assert update["forecast"][0]["previous_rating"] == "High"
    assert update["forecast"][0]["fire_ban_change"] == "issued"

    (update,) = _updates(merge_baseline({}, _feed(fire_ban=True), TODAY), _feed())
    assert update["fire_ban_lifted"] is True
    # Unselected districts aren't reported.
    assert find_updates(old, {}, _feed("Extreme"), [], TODAY) == []


def test_gaps_and_passing_days_are_not_changes():
    old = merge_baseline({}, _feed(fire_ban=True), TODAY)
    # A day, value or whole district missing from the feed, then back again.
    for gap in ({}, {"flinders": {"name": "Flinders", "days": {}}}, _feed(None, None)):
        assert _updates(old, gap) == []
        assert _updates(merge_baseline(old, gap, TODAY), _feed(fire_ban=True)) == []
    # Midnight passes and yesterday drops off.
    assert _updates(old, {"flinders": {"name": "Flinders", "days": {}}}, date(2026, 10, 7)) == []


@pytest.fixture
async def running(hass: HomeAssistant, aioclient_mock, feed_xml, freezer):
    """The integration, set up at 16:00 SA time with a baseline saved."""
    freezer.move_to("2026-10-05T05:30:00+00:00")
    aioclient_mock.get(XML_URL, text=feed_xml.replace("Extreme", "High").replace(">true<", ">false<"))
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_DISTRICTS: ["flinders"]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await _advance(hass, freezer, 31)
    return entry


async def _advance(hass, freezer, seconds):
    freezer.tick(seconds)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


def _set_feed(aioclient_mock, xml):
    aioclient_mock.clear_requests()
    aioclient_mock.get(XML_URL, text=xml)


async def test_event_fires_once_per_update(
    hass: HomeAssistant, running, aioclient_mock, feed_xml, freezer
):
    assert hass.states.get(EVENT).state == "unknown"  # the first fetch isn't an update

    _set_feed(aioclient_mock, feed_xml)
    await _advance(hass, freezer, 1801)  # 16:30: the hourly check is brought forward
    state = hass.states.get(EVENT)
    assert state.attributes["event_type"] == "fire_ban_issued"
    assert [d["name"] for d in state.attributes["districts"]] == ["Flinders"]

    await _advance(hass, freezer, 301)
    assert hass.states.get(EVENT).state == state.state

    # A failed fetch keeps the last event.
    aioclient_mock.clear_requests()
    aioclient_mock.get(XML_URL, status=500)
    await _advance(hass, freezer, 301)
    assert hass.states.get(EVENT).state == state.state


async def test_update_published_while_down_is_reported(
    hass: HomeAssistant, running, aioclient_mock, feed_xml, freezer
):
    assert await hass.config_entries.async_unload(running.entry_id)
    _set_feed(aioclient_mock, feed_xml)
    assert await hass.config_entries.async_setup(running.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(EVENT).state == "unknown"
    await _advance(hass, freezer, 31)
    assert hass.states.get(EVENT).attributes["event_type"] == "fire_ban_issued"


async def _setup_blueprint(hass, tmp_path, **inputs):
    hass.config.config_dir = str(tmp_path)
    target = tmp_path / "blueprints/automation/cfs.yaml"
    target.parent.mkdir(parents=True)
    shutil.copy(Path(__file__).parent.parent / BLUEPRINT, target)
    assert await async_setup_component(
        hass,
        "automation",
        {"automation": {"use_blueprint": {"path": "cfs.yaml", "input": inputs}}},
    )
    await hass.async_block_till_done()
    assert hass.states.async_entity_ids("automation")


async def test_blueprint_notifies(
    hass: HomeAssistant, running, aioclient_mock, feed_xml, freezer, tmp_path
):
    phone_entry = MockConfigEntry(domain="mobile_app")
    phone_entry.add_to_hass(hass)
    phone = dr.async_get(hass).async_get_or_create(
        config_entry_id=phone_entry.entry_id, identifiers={("mobile_app", "x")}, name="Nick's Phone"
    )
    calls = async_mock_service(hass, "notify", "mobile_app_nick_s_phone")
    extra = async_mock_service(hass, "test", "extra")
    await _setup_blueprint(
        hass,
        tmp_path,
        districts=["flinders"],
        notify_devices=[phone.id],
        extra_actions=[{"action": "test.extra", "data": {"text": "{{ title }}"}}],
    )

    _set_feed(aioclient_mock, feed_xml)
    await _advance(hass, freezer, 1801)
    assert len(calls) == 1
    assert calls[0].data["title"] == "Total fire ban issued: Flinders"
    assert calls[0].data["message"] == (
        "Flinders: Today High, TOTAL FIRE BAN issued; "
        "Tomorrow Extreme (was High), TOTAL FIRE BAN issued"
    )
    assert extra[0].data["text"] == "Total fire ban issued: Flinders"

    # Reloading the integration restores the event without notifying again.
    await hass.config_entries.async_reload(running.entry_id)
    await _advance(hass, freezer, 31)
    assert len(calls) == 1

    # A rating change without a new ban.
    _set_feed(aioclient_mock, feed_xml.replace("No Rating", "Moderate"))
    await _advance(hass, freezer, 301)
    assert len(calls) == 2
    assert calls[1].data["title"] == "Fire danger ratings updated"
    assert calls[1].data["message"] == (
        "Flinders: Tomorrow Extreme, total fire ban; Wednesday Moderate (was No Rating)"
    )


@pytest.mark.parametrize(
    ("inputs", "count"),
    [
        ({"districts": ["riverland"]}, 0),
        ({"notify_ratings": False}, 0),
        ({}, 1),
    ],
)
async def test_blueprint_filters(
    hass: HomeAssistant, running, aioclient_mock, feed_xml, freezer, tmp_path, inputs, count
):
    extra = async_mock_service(hass, "test", "extra")
    await _setup_blueprint(hass, tmp_path, extra_actions=[{"action": "test.extra"}], **inputs)
    # Ratings change, but no fire bans.
    _set_feed(aioclient_mock, feed_xml.replace(">true<", ">false<"))
    await _advance(hass, freezer, 1801)
    assert len(extra) == count
