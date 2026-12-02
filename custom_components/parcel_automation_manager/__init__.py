"""Parcel Automation Manager: persistent HA/Telegram notification companion.

Configured with "parcel_automation_manager:" in configuration.yaml. One
blueprint provides user-facing options and events, this component provides
bounded persistence and Telegram message lifecycle handling.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
import logging
import re
import time
from typing import Any
from collections.abc import Mapping

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .logic import ParcelLedger, clean, within_quiet_hours

_LOGGER = logging.getLogger(__name__)
DOMAIN = "parcel_automation_manager"
STORE_VERSION = 1
MAX_EVENT_BYTES = 24_000
INSTANCE_LIMIT = 12


def _bool(value: Any) -> bool:
    return value is True or str(value).lower() in {"true", "on", "yes", "1"}


def _integer(value: Any, default: int = 0, low: int = 0, high: int = 999999) -> int:
    try:
        return min(max(int(value), low), high)
    except (ValueError, TypeError):
        return default


def _parse_event(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and len(value) <= MAX_EVENT_BYTES:
        import json
        try:
            result = json.loads(value)
            return result if isinstance(result, dict) else {}
        except (ValueError, TypeError):
            return {}
    return {}


def _config(data: dict) -> dict:
    """Whitelist inputs; never let event data provide service names or targets."""
    targets = data.get("notify_targets", [])
    if isinstance(targets, str) and targets.lstrip().startswith("["):
        import json
        try:
            targets = json.loads(targets)
        except (ValueError, TypeError):
            targets = []
    if not isinstance(targets, (list, tuple)):
        targets = [targets] if isinstance(targets, str) else []
    targets = [v for v in targets if isinstance(v, str)
               and re.fullmatch(r"notify\.[a-z0-9_]+", v)][:15]
    selected = data.get("events", [])
    if isinstance(selected, str):
        if selected.lstrip().startswith("["):
            import json
            try:
                selected = json.loads(selected)
            except (ValueError, TypeError):
                selected = []
        else:
            selected = [s.strip() for s in selected.split(",")]
    if not isinstance(selected, list):
        selected = []
    return {
        "notifications_allowed": _bool(data.get("notifications_allowed", True)),
        "native_enabled": _bool(data.get("native_enabled", True)),
        "telegram_enabled": _bool(data.get("telegram_enabled", False)),
        "notify_targets": targets,
        "telegram_chat_id": _integer(data.get("telegram_chat_id"), 0, -10**17, 10**17),
        "telegram_mode": data.get("telegram_mode")
        if data.get("telegram_mode") in ("individual", "summary", "both")
        else "summary",
        "telegram_buttons": _bool(data.get("telegram_buttons", True)),
        "telegram_delete_completed": _bool(data.get("telegram_delete_completed", False)),
        "events": selected,
        "emojis": _bool(data.get("emojis", True)),
        "redact": _bool(data.get("redact", False)),
        "dedup_hours": _integer(data.get("dedup_hours"), 24, 1, 720),
        "eta_change_minutes": _integer(data.get("eta_change_minutes"), 30, 0, 1440),
        "exclude_carriers": clean(data.get("exclude_carriers"), 300),
        "quiet_start": clean(data.get("quiet_start"), 8),
        "quiet_end": clean(data.get("quiet_end"), 8),
        "urgent_bypass": _bool(data.get("urgent_bypass", True)),
        "delivered_hours": _integer(data.get("delivered_hours"), 24, 0, 168),
        "max_overview": _integer(data.get("max_overview"), 25, 1, 60),
        "digest_enabled": _bool(data.get("digest_enabled", True)),
        "pickup_enabled": _bool(data.get("pickup_enabled", False)),
        "incoming_sensor": data.get("incoming_sensor", ""),
        "pickup_sensor": data.get("pickup_sensor", ""),
        "delivered_sensor": data.get("delivered_sensor", ""),
        "allowed_user_ids": clean(data.get("allowed_user_ids"), 250),
    }


class Manager:
    def __init__(self, hass: HomeAssistant, saved: dict):
        self.hass = hass
        self.store = Store(hass, STORE_VERSION, DOMAIN)
        self.data = saved if isinstance(saved, dict) else {"instances": {}}
        self.data.setdefault("instances", {})
        self.lock = asyncio.Lock()

    def ledger(self, name):
        instances = self.data["instances"]
        if name not in instances:
            if len(instances) >= INSTANCE_LIMIT:
                raise ValueError("Too many Parcel Automation Manager instances")
            instances[name] = ParcelLedger().snapshot()
        return ParcelLedger(instances[name])

    async def save(self, name, ledger):
        self.data["instances"][name] = ledger.snapshot()
        await self.store.async_save(self.data)

    @staticmethod
    def _instance(data):
        result = clean(data.get("instance"), 100)
        if not re.fullmatch(r"automation\.[a-z0-9_]+", result):
            raise ValueError("Expected an automation entity ID as instance")
        return result

    def _sensor_list(self, entity_id):
        """Read the standardized 'parcels' attribute of a selected HA sensor."""
        if not isinstance(entity_id, str) or not re.fullmatch(r"sensor\.[a-z0-9_]+", entity_id):
            return []
        entity = self.hass.states.get(entity_id)
        if entity is None or entity.state in ("unknown", "unavailable"):
            return []
        value = entity.attributes.get("parcels")
        return value[:500] if isinstance(value, list) else []

    async def _native(self, cfg, title, message):
        if not cfg["native_enabled"] or not cfg["notify_targets"]:
            return
        if not self.hass.services.has_service("notify", "send_message"):
            _LOGGER.warning("notify.send_message is missing; native parcel warning not sent")
            return
        try:
            await self.hass.services.async_call(
                "notify", "send_message",
                {"entity_id": cfg["notify_targets"],
                 "title": title, "message": message},
                blocking=True,
            )
        except Exception as err:
            _LOGGER.warning("Native parcel notification failed: %s", err)

    async def _telegram(self, service, cfg, **kwargs):
        if not cfg["telegram_enabled"] or not cfg["telegram_chat_id"]:
            return None
        if not self.hass.services.has_service("telegram_bot", service):
            _LOGGER.warning("Telegram action %s unavailable", service)
            return None
        args = {"chat_id": cfg["telegram_chat_id"], **kwargs}
        try:
            response = await self.hass.services.async_call(
                "telegram_bot", service, args,
                blocking=True, return_response=service == "send_message",
            )
            return response if service == "send_message" else True
        except Exception as err:
            _LOGGER.warning("Telegram %s failed: %s", service, err)
            return False

    @staticmethod
    def _message_id(response, chat_id):
        if not isinstance(response, Mapping) or not isinstance(response.get("chats"), list):
            return None
        for item in response["chats"]:
            if isinstance(item, dict):
                try:
                    if int(item.get("chat_id")) == chat_id:
                        mid = int(item.get("message_id", 0))
                        return mid if mid > 0 else None
                except (TypeError, ValueError):
                    pass
        return None

    @staticmethod
    def _keyboard(token, muted):
        if muted:
            return [f"Unmute:/pam_un_{token}"]
        return [
            f"Mute 24h:/pam_24_{token}",
            f"Mute to delivery:/pam_del_{token}",
            f"Mute permanently:/pam_all_{token}",
        ]

    async def _individual(self, ledger, outcome, cfg, now):
        """Edit an existing per-parcel message or create one; optional deletion."""
        p = outcome["parcel"]
        chat = str(cfg["telegram_chat_id"])
        old = p.setdefault("telegram", {}).get(chat, {})
        old_id = _integer(old.get("id"), 0)
        if p.get("status") == "delivered" and cfg["telegram_delete_completed"] and old_id:
            # Bot API ordinary deletion is restricted to 48 hours.
            if now - old.get("sent", 0) <= 48 * 3600:
                deleted = await self._telegram("delete_message", cfg, message_id=old_id)
                if deleted is True:
                    p["telegram"].pop(chat, None)
                    return
        title, body = ledger.event_message(outcome, cfg)
        message = title + "\n" + body
        kb = self._keyboard(ledger.token(outcome["key"]), ledger.is_muted(outcome["key"], now)) if cfg["telegram_buttons"] else []
        if old_id:
            # Edits are silent on Telegram; duplicate content is skipped.
            if old.get("text") == message and old.get("muted") == ledger.is_muted(outcome["key"], now):
                return
            result = await self._telegram("edit_message", cfg,
                                          message_id=old_id, message=message,
                                          parse_mode="plain_text", inline_keyboard=kb)
            if result is True:
                p["telegram"][chat] = {**old, "text": message,
                                      "muted": ledger.is_muted(outcome["key"], now)}
                return
        response = await self._telegram(
            "send_message", cfg, message=message, parse_mode="plain_text",
            disable_web_page_preview=True, inline_keyboard=kb,
        )
        mid = self._message_id(response, cfg["telegram_chat_id"])
        if mid:
            p["telegram"][chat] = {
                "id": mid, "sent": now, "text": message,
                "muted": ledger.is_muted(outcome["key"], now),
            }

    async def _dashboard(self, ledger, cfg, now):
        if cfg["telegram_mode"] not in ("summary", "both"):
            return
        text = ledger.overview(cfg, now)
        chat = str(cfg["telegram_chat_id"])
        old = ledger.dashboard.get(chat, {})
        if old.get("text") == text:
            return
        mid = _integer(old.get("id"), 0)
        if mid:
            result = await self._telegram("edit_message", cfg,
                                          message_id=mid, message=text,
                                          parse_mode="plain_text")
            if result is True:
                ledger.dashboard[chat] = {**old, "text": text}
                return
        if not mid and now - old.get("last_attempt", 0) < 3600:
            return
        response = await self._telegram(
            "send_message", cfg, message=text, parse_mode="plain_text",
            disable_web_page_preview=True, disable_notification=True,
        )
        new_id = self._message_id(response, cfg["telegram_chat_id"])
        if not new_id:
            ledger.dashboard[chat] = {**old, "last_attempt": now}
        if new_id:
            ledger.dashboard[chat] = {"id": new_id, "text": text, "sent": now,
                                      "last_attempt": now}

    async def _broadcast(self, cfg, title, message, telegram=True):
        await self._native(cfg, title, message)
        if telegram and cfg["telegram_mode"] in ("individual", "both"):
            await self._telegram(
                "send_message", cfg,
                message=title + "\n" + message,
                parse_mode="plain_text", disable_web_page_preview=True,
            )

    async def process(self, call: ServiceCall):
        data = dict(call.data)
        name = self._instance(data)
        cfg = _config(data)
        kind = clean(data.get("kind"), 40)
        now = time.time()
        async with self.lock:
            ledger = self.ledger(name)
            ledger.prune(now)
            # Use canonical sensor data to keep a dashboard up to date even
            # after restart or when a particular carrier event was missed.
            for field in ("incoming_sensor", "pickup_sensor", "delivered_sensor"):
                ledger.ingest_sensor(self._sensor_list(cfg[field]), now)
            if kind in {"registered", "status", "delivered", "eta",
                        "outgoing_status", "outgoing_delivered"}:
                payload = _parse_event(data.get("parcel_json"))
                outcome = ledger.event(kind, payload, cfg, now)
                if outcome and outcome["should_notify"] and cfg["notifications_allowed"]:
                    if kind == "eta":
                        before = payload.get("old_planned_from")
                        after = payload.get("new_planned_from")
                        if before and after:
                            try:
                                old_time = datetime.fromisoformat(str(before).replace("Z", "+00:00"))
                                new_time = datetime.fromisoformat(str(after).replace("Z", "+00:00"))
                                delta = abs((new_time - old_time).total_seconds())
                                if delta < cfg["eta_change_minutes"] * 60:
                                    outcome["should_notify"] = False
                            except (ValueError, TypeError):
                                outcome["should_notify"] = False
                    if outcome["should_notify"]:
                        urgency = outcome["option"] == "problem"
                        local = dt_util.as_local(dt_util.utcnow()).strftime("%H:%M")
                        quiet = within_quiet_hours(
                            cfg["quiet_start"], cfg["quiet_end"], local)
                        if not quiet or (urgency and cfg["urgent_bypass"]):
                            title, message = ledger.event_message(outcome, cfg)
                            await self._native(cfg, title, message)
                            if cfg["telegram_mode"] in ("individual", "both"):
                                await self._individual(ledger, outcome, cfg, now)
                # Completion may need to remove or update an earlier
                # individual message even if "delivered" notifications
                # were disabled; always allow cleanup on final delivery.
                if (outcome and outcome["parcel"].get("status") == "delivered"
                        and cfg["telegram_mode"] in ("individual", "both")
                        and cfg["telegram_delete_completed"]
                        and not outcome["should_notify"]):
                    await self._individual(ledger, outcome, cfg, now)
            elif kind in ("digest", "pickup"):
                if kind == "digest" and cfg["digest_enabled"] and cfg["notifications_allowed"]:
                    count = len([p for p in ledger.packages.values() if p.get("status") != "delivered"])
                    if count:
                        await self._broadcast(cfg, "Parcel daily overview", ledger.overview(cfg, now))
                elif kind == "pickup" and cfg["pickup_enabled"] and cfg["notifications_allowed"]:
                    pickups = ledger.pickups(cfg)
                    if pickups:
                        rows = [f"{p.get('carrier')}: {p.get('sender') or p.get('barcode')} "
                                f"at {p.get('pickup_point') or 'pickup point'}"
                                for p in pickups[:25]]
                        await self._broadcast(cfg, "Parcels waiting for collection", "\n".join(rows))
            if cfg["telegram_enabled"] and cfg["telegram_chat_id"]:
                await self._dashboard(ledger, cfg, now)
            await self.save(name, ledger)

    async def callback(self, call: ServiceCall):
        data = dict(call.data)
        name = self._instance(data)
        cfg = _config(data)
        attrs = _parse_event(data.get("callback_json"))
        if not cfg["telegram_enabled"] or not cfg["telegram_buttons"]:
            return
        try:
            if int(attrs.get("chat_id", 0)) != cfg["telegram_chat_id"]:
                return
        except (ValueError, TypeError):
            return
        allowed = {x.strip() for x in cfg["allowed_user_ids"].split(",") if x.strip()}
        if allowed and str(attrs.get("user_id", "")) not in allowed:
            return
        if attrs.get("event_type") != "telegram_callback":
            return
        command = str(attrs.get("data") or attrs.get("command") or "")
        found = re.fullmatch(r"/pam_(24|del|all|un)_([a-f0-9]{14})", command)
        if not found:
            return
        mode = {"24": "24h", "del": "until_delivered",
                "all": "forever", "un": "unmute"}[found.group(1)]
        async with self.lock:
            ledger = self.ledger(name)
            key = ledger.find_by_token(found.group(2))
            if not key or not ledger.mute(key, mode):
                return
            await self.save(name, ledger)
            callback_id = clean(attrs.get("id"), 100)
            if callback_id and self.hass.services.has_service("telegram_bot", "answer_callback_query"):
                try:
                    await self.hass.services.async_call(
                        "telegram_bot", "answer_callback_query",
                        {"callback_query_id": callback_id,
                         "message": "Parcel notification preference updated"},
                        blocking=True,
                    )
                except Exception:
                    _LOGGER.debug("Could not acknowledge Telegram parcel callback")
            pkg = ledger.packages[key]
            current = pkg.get("telegram", {}).get(str(cfg["telegram_chat_id"]), {})
            if current.get("id") and self.hass.services.has_service(
                    "telegram_bot", "edit_replymarkup"):
                await self._telegram(
                    "edit_replymarkup", cfg,
                    message_id=current["id"],
                    inline_keyboard=self._keyboard(
                        found.group(2), ledger.is_muted(key)),
                )
                current["muted"] = ledger.is_muted(key)
            await self._dashboard(ledger, cfg, time.time())
            await self.save(name, ledger)

    async def link(self, call: ServiceCall):
        name = self._instance(call.data)
        async with self.lock:
            ledger = self.ledger(name)
            if ledger.link(call.data.get("primary_barcode"), call.data.get("alias_barcode")):
                await self.save(name, ledger)

    async def mute(self, call: ServiceCall, mode=None):
        name = self._instance(call.data)
        async with self.lock:
            ledger = self.ledger(name)
            desired = mode or call.data.get("mode", "24h")
            if ledger.mute(call.data.get("barcode"), desired):
                await self.save(name, ledger)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    saved = await Store(hass, STORE_VERSION, DOMAIN).async_load()
    manager = Manager(hass, saved or {"instances": {}})
    hass.data[DOMAIN] = manager
    hass.services.async_register(DOMAIN, "process", manager.process)
    hass.services.async_register(DOMAIN, "telegram_callback", manager.callback)
    hass.services.async_register(DOMAIN, "link_parcels", manager.link)
    hass.services.async_register(DOMAIN, "mute", manager.mute)

    async def async_unmute(call: ServiceCall):
        await manager.mute(call, "unmute")

    hass.services.async_register(DOMAIN, "unmute", async_unmute)
    return True
