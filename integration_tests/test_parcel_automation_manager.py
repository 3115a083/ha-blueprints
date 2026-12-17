"""Real Home Assistant 2026.11 tests for Parcel Automation Manager.

All services and parcel data are simulated. No real Telegram or carrier needed.
"""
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

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "blueprints/automation/parcel_automation_manager/parcel_automation_manager.yaml"
SUMMARY = "input_text.parcel_manager_summary"
DEDUP = "input_text.parcel_manager_last_event"
MUTED = "input_text.parcel_manager_muted"


def parcel(code="TRACK123", carrier="DHL", status="registered"):
    return {
        "barcode": code, "carrier": carrier, "status": status, "sender": "Parcel Store",
        "planned_from": "2026-12-04T10:00:00+01:00",
        "url": "https://example.com/tracking",
    }


def expanded(**values):
    blueprint = Blueprint(load_yaml(str(PATH)), expected_domain="automation",
                          schema=BLUEPRINT_SCHEMA)
    assert blueprint.validate() is None
    opts = BlueprintInputs(blueprint, {
        "use_blueprint": {
            "path": "parcel_automation_manager.yaml",
            "input": values,
        }
    })
    opts.validate()
    return opts.async_substitute()


async def setup_test(tmp_path, **options):
    hass = HomeAssistant(str(tmp_path))
    hass.config_entries = ConfigEntries(hass, {})
    loader.async_setup(hass)
    # HA 2026.12+ registry loading waits for initialized config entries.
    await hass.config_entries.async_initialize()
    await trigger_helper.async_setup(hass)
    calls = []
    counter = 700

    async def record(call):
        nonlocal counter
        data = dict(call.data)
        calls.append((call.domain, call.service, data))
        if (call.domain, call.service) == ("input_text", "set_value"):
            target = call.data.get("entity_id", [])
            if isinstance(target, str):
                target = [target]
            for entity_id in target:
                hass.states.async_set(entity_id, str(data["value"]))
        if (call.domain, call.service) == ("telegram_bot", "send_message"):
            counter += 1
            return {"chats": [{"chat_id": 12345, "message_id": counter}]}
        return None

    hass.services.async_register("notify", "send_message", record)
    hass.services.async_register("input_text", "set_value", record)
    for service in ("send_message", "edit_message"):
        hass.services.async_register(
            "telegram_bot", service, record,
            supports_response=(SupportsResponse.OPTIONAL
                               if service == "send_message" else SupportsResponse.NONE),
        )

    hass.states.async_set("sensor.parcel_aggregator_incoming_parcels", "0", {"parcels": []})
    hass.states.async_set("sensor.parcel_aggregator_awaiting_pickup", "0", {"parcels": []})
    hass.states.async_set(SUMMARY, "")
    hass.states.async_set(DEDUP, "")
    hass.states.async_set(MUTED, "")

    cfg = expanded(quiet_start="00:00:00", quiet_end="00:00:00", **options)
    actions = await async_validate_actions_config(
        hass, cv.SCRIPT_SCHEMA([{"variables": cfg["variables"]}, *cfg["actions"]]))
    script = Script(hass, actions, "Parcel Manager", "automation", script_mode="queued")

    def snapshot(incoming=None, pickup=None):
        for eid, value in (
            ("sensor.parcel_aggregator_incoming_parcels", incoming),
            ("sensor.parcel_aggregator_awaiting_pickup", pickup),
        ):
            if value is not None:
                hass.states.async_set(eid, str(len(value)), {"parcels": value})

    async def run(kind, payload=None):
        await script.async_run({
            "trigger": {
                "id": kind, "event": SimpleNamespace(data=payload or {})
            },
            "this": SimpleNamespace(entity_id="automation.parcel_manager_lite"),
        }, Context())
        await hass.async_block_till_done()

    return hass, calls, snapshot, run


def service_calls(calls, domain, service):
    return [d for a, b, d in calls if (a, b) == (domain, service)]


@pytest.mark.asyncio
async def test_native_only_no_telegram_and_selected_event_filter(tmp_path):
    hass, calls, snapshot, run = await setup_test(
        tmp_path, native_enabled=True,
        notify_entities=["notify.phone", "notify.tablet"],
        selected_events=["new", "delivered"],
    )
    try:
        await run("registered", parcel())
        native = service_calls(calls, "notify", "send_message")
        assert len(native) == 1
        assert native[0]["entity_id"] == ["notify.phone", "notify.tablet"]
        assert "TRACK123" in native[0]["message"]
        await run("status", parcel(status="in_transit") | {"new_status": "in_transit"})
        assert len(service_calls(calls, "notify", "send_message")) == 1
        await run("delivered", parcel(status="delivered"))
        assert len(service_calls(calls, "notify", "send_message")) == 2
        assert not service_calls(calls, "telegram_bot", "send_message")
    finally:
        await hass.async_stop()


@pytest.mark.asyncio
async def test_consecutive_exact_code_dedup_never_hides_distinct_codes(tmp_path):
    hass, calls, snapshot, run = await setup_test(
        tmp_path, notify_entities=["notify.phone"], last_event_helper=DEDUP,
        selected_events=["new"],
    )
    try:
        await run("registered", parcel())
        first = hass.states.get(DEDUP).state
        assert len(first) < 100
        assert "|" in first
        await run("registered", parcel(carrier="Amazon", status="in_transit"))
        assert len(service_calls(calls, "notify", "send_message")) == 1
        await run("registered", parcel(code="TRACK456", carrier="Amazon"))
        assert len(service_calls(calls, "notify", "send_message")) == 2
    finally:
        await hass.async_stop()


@pytest.mark.asyncio
async def test_manual_mute_and_no_emoji_or_sender(tmp_path):
    hass, calls, snapshot, run = await setup_test(
        tmp_path, notify_entities=["notify.phone"], mute_helper=MUTED,
        selected_events=["new"], use_emojis=False, private_notifications=True,
    )
    try:
        hass.states.async_set(MUTED, " TRACK123, OTHER ")
        await run("registered", parcel())
        assert not service_calls(calls, "notify", "send_message")
        await run("registered", parcel(code="OTHER2"))
        messages = service_calls(calls, "notify", "send_message")
        assert len(messages) == 1
        assert "📦" not in messages[0]["title"]
        assert "Sender" not in messages[0]["message"]
    finally:
        await hass.async_stop()


@pytest.mark.asyncio
async def test_telegram_summary_is_saved_edited_and_hash_prevents_repeat(tmp_path):
    hass, calls, snapshot, run = await setup_test(
        tmp_path, native_enabled=False, telegram_mode="summary",
        telegram_chat_id=12345, summary_id_helper=SUMMARY,
    )
    try:
        snapshot(incoming=[parcel()])
        await run("snapshot")
        sends = service_calls(calls, "telegram_bot", "send_message")
        assert len(sends) == 1
        saved = hass.states.get(SUMMARY).state
        assert saved.startswith("701|")
        await run("snapshot")
        assert len(service_calls(calls, "telegram_bot", "send_message")) == 1
        assert not service_calls(calls, "telegram_bot", "edit_message")
        snapshot(incoming=[parcel(status="out_for_delivery")])
        await run("snapshot")
        edits = service_calls(calls, "telegram_bot", "edit_message")
        assert len(edits) == 1
        assert edits[0]["message_id"] == 701
        assert "out_for_delivery" in edits[0]["message"]
        assert not service_calls(calls, "notify", "send_message")
    finally:
        await hass.async_stop()


@pytest.mark.asyncio
async def test_telegram_without_helper_creates_only_daily_fresh_summary(tmp_path):
    hass, calls, snapshot, run = await setup_test(
        tmp_path, native_enabled=False, telegram_mode="summary",
        telegram_chat_id=12345,
    )
    try:
        snapshot(incoming=[parcel()])
        await run("snapshot")
        assert not service_calls(calls, "telegram_bot", "send_message")
        await run("digest")
        assert len(service_calls(calls, "telegram_bot", "send_message")) == 1
        await run("snapshot")
        assert len(service_calls(calls, "telegram_bot", "send_message")) == 1
    finally:
        await hass.async_stop()


@pytest.mark.asyncio
async def test_empty_daily_summary_does_not_send_telegram_without_helper(tmp_path):
    hass, calls, snapshot, run = await setup_test(
        tmp_path, native_enabled=False, telegram_mode="summary",
        telegram_chat_id=12345,
    )
    try:
        # A daily report must not create a new empty Telegram message.
        await run("digest")
        assert not service_calls(calls, "telegram_bot", "send_message")
        snapshot(incoming=[parcel()])
        await run("digest")
        assert len(service_calls(calls, "telegram_bot", "send_message")) == 1
    finally:
        await hass.async_stop()


@pytest.mark.asyncio
async def test_pickup_reminder_native_and_alert_telegram(tmp_path):
    hass, calls, snapshot, run = await setup_test(
        tmp_path, notify_entities=["notify.phone"],
        telegram_mode="individual", telegram_chat_id=12345,
        pickup_enabled=True,
    )
    try:
        snapshot(pickup=[parcel(status="at_pickup_point")])
        await run("pickup")
        assert len(service_calls(calls, "notify", "send_message")) == 1
        assert len(service_calls(calls, "telegram_bot", "send_message")) == 1
        assert "pickup point" in service_calls(
            calls, "notify", "send_message")[0]["message"]
    finally:
        await hass.async_stop()
