"""Real HA 2026.11 blueprint/schema and fake native/Telegram service tests."""
import json
from pathlib import Path
from types import SimpleNamespace
import pytest

from homeassistant import loader
from homeassistant.components.blueprint.models import Blueprint, BlueprintInputs
from homeassistant.components.blueprint.schemas import BLUEPRINT_SCHEMA
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import Context, HomeAssistant, SupportsResponse
from homeassistant.helpers import config_validation as cv, trigger as trigger_helper
from homeassistant.helpers.script import Script, async_validate_actions_config
from homeassistant.util.yaml import load_yaml

from custom_components.parcel_automation_manager import async_setup, DOMAIN

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "blueprints/automation/parcel_automation_manager/parcel_automation_manager.yaml"
INSTANCE = "automation.parcel_manager_test"

def parcel(barcode="123", carrier="DHL", status="registered"):
    return {
        "barcode": barcode, "carrier": carrier, "status": status,
        "sender": "Parcel shop",
        "planned_from": "2026-12-04T10:00:00+01:00",
        "url": "https://example.com/parcel",
    }


def expanded(**values):
    blueprint = Blueprint(load_yaml(str(PATH)), expected_domain="automation",
                          schema=BLUEPRINT_SCHEMA)
    assert blueprint.validate() is None
    opts = BlueprintInputs(blueprint, {
        "use_blueprint": {"path": "parcel_automation_manager.yaml", "input": values}
    })
    opts.validate()
    return opts.async_substitute()


async def setup_test(tmp_path, **options):
    hass = HomeAssistant(str(tmp_path))
    hass.config_entries = ConfigEntries(hass, {})
    loader.async_setup(hass)
    await trigger_helper.async_setup(hass)
    calls = []
    count = 100
    async def record(call):
        nonlocal count
        calls.append((call.domain, call.service, dict(call.data)))
        if (call.domain, call.service) == ("telegram_bot", "send_message"):
            count += 1
            return {"chats": [{"chat_id": 12345, "message_id": count}]}
        return None

    hass.services.async_register("notify", "send_message", record)
    for service in ("send_message", "edit_message", "delete_message",
                    "answer_callback_query"):
        hass.services.async_register(
            "telegram_bot", service, record,
            supports_response=(SupportsResponse.OPTIONAL
                               if service == "send_message" else SupportsResponse.NONE),
        )
    await async_setup(hass, {})
    configuration = expanded(**options)
    actions = await async_validate_actions_config(
        hass, cv.SCRIPT_SCHEMA([{"variables": configuration["variables"]},
                                *configuration["actions"]])
    )
    script = Script(hass, actions, "Parcel manager test", "automation",
                    script_mode="queued")

    def stock(incoming=None, pickup=None, delivered=None):
        for entity_id, items in (
            ("sensor.parcel_aggregator_incoming_parcels", incoming),
            ("sensor.parcel_aggregator_awaiting_pickup", pickup),
            ("sensor.parcel_aggregator_delivered_parcels", delivered),
        ):
            hass.states.async_set(entity_id, str(len(items or [])),
                                  {"parcels": items or []})

    async def run(kind, payload=None, callback=None):
        trigger = {
            "id": kind, "event": SimpleNamespace(data=payload or {}),
            "to_state": SimpleNamespace(attributes=callback or {}),
        }
        await script.async_run({
            "trigger": trigger,
            "this": SimpleNamespace(entity_id=INSTANCE),
        }, Context())
        await hass.async_block_till_done()

    return hass, calls, stock, run


def calls_for(calls, domain, service):
    return [data for d, s, data in calls if (d, s) == (domain, service)]


@pytest.mark.asyncio
async def test_blueprint_native_only_and_exact_carrier_duplicate(tmp_path):
    hass, calls, stock, run = await setup_test(
        tmp_path, native_notify_entities=["notify.phone"],
        selected_events=["new", "delivered"],
    )
    try:
        stock()
        await run("registered", parcel())
        self_native = calls_for(calls, "notify", "send_message")
        assert len(self_native) == 1
        assert "Tracking: 123" in self_native[0]["message"]
        assert not calls_for(calls, "telegram_bot", "send_message")
        await run("registered", parcel(carrier="Amazon"))
        assert len(calls_for(calls, "notify", "send_message")) == 1
        await run("delivered", parcel(status="delivered"))
        assert len(calls_for(calls, "notify", "send_message")) == 2
    finally:
        await hass.async_stop()


@pytest.mark.asyncio
async def test_telegram_individual_edits_and_mute_callback(tmp_path):
    hass, calls, stock, run = await setup_test(
        tmp_path, native_enabled=False,
        telegram_enabled=True, telegram_chat_id=12345,
        telegram_mode="individual",
        selected_events=["new", "in_transit", "delivered"],
    )
    try:
        stock()
        await run("registered", parcel())
        sent = calls_for(calls, "telegram_bot", "send_message")
        assert len(sent) == 1
        assert "Mute 24h" in str(sent[0]["inline_keyboard"])
        await run("status", parcel(status="in_transit") | {"new_status": "in_transit"})
        assert len(calls_for(calls, "telegram_bot", "send_message")) == 1
        assert len(calls_for(calls, "telegram_bot", "edit_message")) == 1

        key = hass.data[DOMAIN].ledger(INSTANCE).token("123")
        await run("telegram_callback", callback={
            "event_type": "telegram_callback", "chat_id": 12345,
            "user_id": 55, "id": "test_cb_1", "data": f"/pam_24_{key}",
        })
        assert hass.data[DOMAIN].ledger(INSTANCE).is_muted("123")
        assert len(calls_for(calls, "telegram_bot", "answer_callback_query")) == 1
        await run("delivered", parcel(status="delivered"))
        assert len(calls_for(calls, "telegram_bot", "send_message")) == 1
    finally:
        await hass.async_stop()


@pytest.mark.asyncio
async def test_summary_message_edited_without_duplicate_push(tmp_path):
    hass, calls, stock, run = await setup_test(
        tmp_path, native_enabled=False,
        telegram_enabled=True, telegram_chat_id=12345,
        telegram_mode="summary",
    )
    try:
        stock()
        await run("registered", parcel())
        assert len(calls_for(calls, "telegram_bot", "send_message")) == 1
        first_id = hass.data[DOMAIN].ledger(INSTANCE).dashboard["12345"]["id"]
        assert first_id == 101
        await run("registered", parcel())
        assert len(calls_for(calls, "telegram_bot", "send_message")) == 1
        await run("status", parcel(status="in_transit") | {"new_status": "in_transit"})
        edits = calls_for(calls, "telegram_bot", "edit_message")
        assert len(edits) == 1
        assert edits[0]["message_id"] == 101
    finally:
        await hass.async_stop()


@pytest.mark.asyncio
async def test_daily_digest_and_pickup_are_native_notification_targets(tmp_path):
    hass, calls, stock, run = await setup_test(
        tmp_path, native_notify_entities=["notify.phone", "notify.tablet"],
        telegram_enabled=False, pickup_reminders_enabled=True,
    )
    try:
        stock(incoming=[parcel()], pickup=[
            parcel(barcode="COLLECT", status="at_pickup_point")
            | {"pickup_point": "ParcelShop"}
        ])
        await run("digest")
        await run("pickup")
        messages = calls_for(calls, "notify", "send_message")
        assert len(messages) == 2
        assert messages[0]["entity_id"] == ["notify.phone", "notify.tablet"]
        assert "ParcelShop" in messages[1]["message"]
    finally:
        await hass.async_stop()


@pytest.mark.asyncio
async def test_restart_persistence_reopen_ledger_from_store(tmp_path):
    hass, calls, stock, run = await setup_test(
        tmp_path, native_notify_entities=["notify.phone"],
    )
    try:
        stock()
        await run("registered", parcel())
        record = hass.data[DOMAIN].ledger(INSTANCE).snapshot()
        assert "123" in record["packages"]
        assert "registered" in record["packages"]["123"]["seen"]
        assert len(calls_for(calls, "notify", "send_message")) == 1
    finally:
        await hass.async_stop()
