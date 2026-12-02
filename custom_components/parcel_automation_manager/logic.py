"""Pure parcel bookkeeping for Parcel Automation Manager.

No Home Assistant imports: business rules are unit-testable without a live HA
instance. Persistent state is owned by the integration, never by input_text.
"""
from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256
import re
import time

STATUSES = {
    "registered", "in_transit", "out_for_delivery", "at_pickup_point",
    "delivered", "returning", "problem", "unknown",
}
EVENT_OPTIONS = STATUSES | {"new", "eta_changed", "outgoing_delivered", "outgoing_status"}
STATUS_LABELS = {
    "registered": "Registered",
    "in_transit": "In transit",
    "out_for_delivery": "Out for delivery",
    "at_pickup_point": "Ready for pickup",
    "delivered": "Delivered",
    "returning": "Returning",
    "problem": "Delivery problem",
    "unknown": "Status unknown",
}
STATUS_EMOJI = {
    "registered": "📦", "in_transit": "🚚",
    "out_for_delivery": "🚛", "at_pickup_point": "📍",
    "delivered": "✅", "returning": "↩️",
    "problem": "⚠️", "unknown": "❔",
}
STATUS_ORDER = {
    "registered": 0, "unknown": 0, "in_transit": 1,
    "out_for_delivery": 2, "at_pickup_point": 2,
    "problem": 2, "returning": 3, "delivered": 4,
}
MAX_PARCELS = 500
MAX_SEEN = 40
RETENTION_SECONDS = 40 * 86400


def clean(value, maximum=140):
    """Keep parcel API text untrusted, bounded and single-line."""
    if value is None:
        return ""
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(value)).strip()[:maximum]


def code(value):
    """Normalize case and surrounding whitespace, not punctuation."""
    return clean(value, 160).upper()


def selected_events(config):
    raw = config.get("events", [])
    if isinstance(raw, str):
        raw = [s.strip() for s in raw.split(",")]
    return set(raw) & EVENT_OPTIONS if isinstance(raw, list) else set()


def fingerprint(kind, parcel):
    status = parcel.get("status", "")
    if kind == "registered":
        return "registered"
    if kind in {"delivered", "outgoing_delivered"}:
        return kind
    if kind == "eta":
        return "eta:" + clean(parcel.get("planned_from"), 100)
    if kind in {"status", "outgoing_status"}:
        return kind + ":" + status
    return kind + ":" + status


def event_option(kind, parcel):
    if kind == "registered":
        return "new"
    if kind == "eta":
        return "eta_changed"
    if kind == "delivered":
        return "delivered"
    if kind == "outgoing_delivered":
        return "outgoing_delivered"
    if kind == "outgoing_status":
        return "outgoing_status"
    if kind == "status":
        return parcel.get("status") or "unknown"
    return ""


def within_quiet_hours(start, end, hourminute):
    """Quiet range supports midnight crossing; equal endpoints disable."""
    if not start or not end or start == end:
        return False
    try:
        def minutes(v):
            parts = v.split(":")
            return int(parts[0]) * 60 + int(parts[1])
        a, b, now = minutes(start), minutes(end), minutes(hourminute)
        if not (0 <= a < 1440 and 0 <= b < 1440 and 0 <= now < 1440):
            return False
        return a <= now < b if a < b else (now >= a or now < b)
    except (ValueError, IndexError, AttributeError):
        return False


class ParcelLedger:
    """One ledger per automation instance; JSON-serializable throughout."""

    def __init__(self, state=None):
        value = state if isinstance(state, dict) else {}
        self.packages = value.get("packages", {}) if isinstance(value.get("packages", {}), dict) else {}
        self.aliases = value.get("aliases", {}) if isinstance(value.get("aliases", {}), dict) else {}
        self.dashboard = value.get("dashboard", {}) if isinstance(value.get("dashboard", {}), dict) else {}

    def snapshot(self):
        return {"packages": self.packages, "aliases": self.aliases, "dashboard": self.dashboard}

    def canonical(self, tracking):
        current = code(tracking)
        for _ in range(8):
            next_value = self.aliases.get(current)
            if not isinstance(next_value, str) or not next_value or next_value == current:
                break
            current = next_value
        return current

    def link(self, primary, alias):
        a, b = self.canonical(primary), self.canonical(alias)
        if not a or not b or a == b:
            return False
        self.aliases[b] = a
        if b in self.packages:
            secondary = self.packages.pop(b)
            if a in self.packages:
                p = self.packages[a]
                p["seen"].update(secondary.get("seen", {}))
                p["carriers"] = sorted(set(p.get("carriers", []) + secondary.get("carriers", [])))
                if STATUS_ORDER.get(secondary.get("status", "unknown"), 0) > STATUS_ORDER.get(
                        p.get("status", "unknown"), 0):
                    p["status"] = secondary["status"]
                    p["delivered_at"] = secondary.get("delivered_at", 0)
                p["muted_until"] = max(p.get("muted_until", 0), secondary.get("muted_until", 0))
                p["muted_forever"] = bool(p.get("muted_forever") or secondary.get("muted_forever"))
                p["muted_until_delivery"] = bool(
                    p.get("muted_until_delivery") or secondary.get("muted_until_delivery"))
            else:
                self.packages[a] = secondary
                self.packages[a]["barcode"] = a
        return True

    def find_by_token(self, token):
        if not re.fullmatch(r"[a-f0-9]{14}", token or ""):
            return None
        for key in self.packages:
            if sha256(key.encode()).hexdigest()[:14] == token:
                return key
        return None

    @staticmethod
    def token(key):
        return sha256(key.encode()).hexdigest()[:14]

    def _identity(self, item, at, index=0):
        tracking = self.canonical(item.get("barcode"))
        if tracking:
            return tracking
        # No tracking number => do not merge on a weak sender/ETA guess.
        carrier = clean(item.get("carrier"), 80)
        return "NO_CODE:" + sha256(
            f"{carrier}|{at}|{index}|{clean(item.get('sender'))}".encode()
        ).hexdigest()[:20].upper()

    def _update(self, key, item, now, status_override=None, from_sensor=False):
        if key not in self.packages:
            self.packages[key] = {
                "barcode": code(item.get("barcode")),
                "carrier": clean(item.get("carrier"), 60),
                "carriers": [],
                "sender": "", "receiver": "", "contents": "", "url": "",
                "pickup_point": "", "status": "unknown", "planned_from": "",
                "seen": {}, "updated": now, "delivered_at": 0,
                "muted_until": 0, "muted_until_delivery": False,
                "muted_forever": False, "telegram": {},
            }
        p = self.packages[key]
        carrier = clean(item.get("carrier"), 60)
        if carrier and carrier not in p["carriers"]:
            p["carriers"].append(carrier)
        if carrier:
            p["carrier"] = carrier
        for field in ("sender", "receiver", "contents", "url", "pickup_point"):
            if item.get(field):
                p[field] = clean(item.get(field), 300 if field == "url" else 140)
        if item.get("planned_from"):
            p["planned_from"] = clean(item["planned_from"], 80)
        status = status_override or item.get("status")
        if status in ("delivered", "returning", "at_pickup_point"):
            # A completed/pickup shipment has no pending delivery ETA.
            p["planned_from"] = ""
        if status in STATUSES:
            # Sensor snapshots can lag a delivered event. Never regress the
            # terminal status or its delivery timestamp on that lagging data.
            if not (p["status"] == "delivered" and status != "delivered"):
                # Late carrier events must not demote an advanced delivery.
                # This applies to both sensor snapshots and live events.
                if STATUS_ORDER.get(status, 0) >= STATUS_ORDER.get(p["status"], 0):
                    p["status"] = status
        if p["status"] == "delivered" and not p["delivered_at"]:
            p["delivered_at"] = now
        p["updated"] = now
        return p

    def ingest_sensor(self, items, now):
        """Reconcile snapshots for summary only; do not generate alerts."""
        if not isinstance(items, list):
            return
        for i, item in enumerate(items[:MAX_PARCELS]):
            if not isinstance(item, Mapping) or not code(item.get("barcode")):
                continue
            key = self._identity(item, now, i)
            self._update(key, item, now, from_sensor=True)

    def event(self, kind, payload, config, now=None):
        """Apply every event, including unselected/muted events, once."""
        now = float(now if now is not None else time.time())
        if kind not in {"registered", "status", "delivered", "eta",
                        "outgoing_status", "outgoing_delivered"}:
            return None
        if not isinstance(payload, dict):
            return None
        # Skip malformed events rather than merging unrelated shipments.
        tracking = code(payload.get("barcode"))
        # No tracking code: deliver an independent alert instead of
        # deduplicating on weak sender/ETA similarity and hiding parcels.
        key = (self.canonical(tracking) if tracking else
               self._identity(payload, now))
        status = payload.get("new_status") if kind in {"status", "outgoing_status"} else (
            "delivered" if kind in {"delivered", "outgoing_delivered"} else None)
        if kind == "eta":
            payload = dict(payload)
            payload["planned_from"] = payload.get("new_planned_from")
        p = self._update(key, payload, now, status_override=status)
        # Clear until-delivery mute on successful completion; delivered can notify.
        if p["status"] == "delivered":
            p["muted_until_delivery"] = False
        sig = fingerprint(kind, p)
        seen = p["seen"]
        window = min(max(int(config.get("dedup_hours", 24)), 1), 720) * 3600
        duplicate = sig in seen and now - seen[sig] < window
        seen[sig] = now
        if len(seen) > MAX_SEEN:
            for name in sorted(seen, key=seen.get)[:-MAX_SEEN]:
                del seen[name]
        filtered_carriers = [c.strip().lower() for c in str(
            config.get("exclude_carriers", "")).split(",") if c.strip()]
        selected = event_option(kind, p) in selected_events(config)
        muted = self.is_muted(key, now)
        return {
            "key": key, "parcel": p, "option": event_option(kind, p),
            "should_notify": (not duplicate and selected and not muted
                              and clean(payload.get("carrier")).lower() not in filtered_carriers),
            "duplicate": duplicate,
            "muted": muted,
        }

    def is_muted(self, key, now=None):
        p = self.packages.get(self.canonical(key), {})
        now = float(now if now is not None else time.time())
        return bool(p.get("muted_forever") or p.get("muted_until_delivery")
                    or p.get("muted_until", 0) > now)

    def mute(self, key, mode, now=None):
        key = self.canonical(key)
        p = self.packages.get(key)
        if p is None:
            return False
        now = float(now if now is not None else time.time())
        if mode == "24h":
            p["muted_until"] = now + 86400
        elif mode == "until_delivered":
            p["muted_until_delivery"] = True
        elif mode == "forever":
            p["muted_forever"] = True
        elif mode == "unmute":
            p["muted_until"] = 0
            p["muted_forever"] = False
            p["muted_until_delivery"] = False
        else:
            return False
        return True

    def prune(self, now=None):
        now = float(now if now is not None else time.time())
        if len(self.packages) <= MAX_PARCELS:
            candidates = [
                k for k, p in self.packages.items()
                if now - p.get("updated", now) > RETENTION_SECONDS
            ]
        else:
            candidates = sorted(
                self.packages, key=lambda k: self.packages[k].get("updated", 0)
            )[:max(0, len(self.packages) - MAX_PARCELS)]
        for key in candidates:
            del self.packages[key]

    def event_message(self, outcome, config):
        p, kind = outcome["parcel"], outcome["option"]
        status = p.get("status", "unknown")
        label = ("New parcel" if kind == "new" else
                 "Delivery time changed" if kind == "eta_changed" else
                 "Outgoing parcel delivered" if kind == "outgoing_delivered" else
                 "Outgoing parcel updated" if kind == "outgoing_status" else
                 STATUS_LABELS.get(kind, "Parcel updated"))
        emoji = STATUS_EMOJI.get(status, "📦") + " " if config.get("emojis", True) else ""
        title = f"{emoji}{label}"
        lines = [f"Carrier: {', '.join(p.get('carriers', [])[:3]) or 'Unknown'}"]
        if not config.get("redact", False):
            if p.get("sender"):
                lines.append("Sender: " + p["sender"])
            if p.get("contents"):
                lines.append("Contents: " + p["contents"])
        lines.append("Tracking: " + (p.get("barcode") or "Not supplied"))
        if p.get("pickup_point") and status == "at_pickup_point":
            lines.append("Pickup point: " + p["pickup_point"])
        if p.get("planned_from"):
            lines.append("Expected: " + p["planned_from"])
        if p.get("url") and p["url"].startswith(("https://", "http://")):
            lines.append("Tracking link: " + p["url"])
        return title, "\n".join(lines)

    def overview(self, config, now=None):
        now = float(now if now is not None else time.time())
        emoji = "📦 " if config.get("emojis", True) else ""
        heading = emoji + "Parcel overview"
        exclude = [c.strip().lower() for c in str(
            config.get("exclude_carriers", "")).split(",") if c.strip()]
        keep = max(0, min(int(config.get("delivered_hours", 24)), 168)) * 3600
        items = []
        for key, p in self.packages.items():
            if p.get("carrier", "").lower() in exclude:
                continue
            if (p.get("status") == "delivered"
                    and (not keep or now - p.get("delivered_at", now) > keep)):
                continue
            items.append((key, p))
        items.sort(key=lambda t: (
            t[1].get("status") == "delivered",
            t[1].get("planned_from", ""),
            t[1].get("carrier", ""),
        ))
        maximum = max(1, min(int(config.get("max_overview", 25)), 60))
        result = [heading, f"Active or recently delivered: {len(items)}"]
        for key, p in items[:maximum]:
            mark = STATUS_EMOJI.get(p["status"], "📦") + " " if config.get("emojis", True) else ""
            who = p.get("sender", "") if not config.get("redact") else ""
            barcode = p.get("barcode", "")
            name = f"{who} ({barcode})" if who and barcode else (who or barcode or "Parcel")
            muted = " [muted]" if self.is_muted(key, now) else ""
            carrier_list = " / ".join(p.get("carriers", [])[:2]) or p["carrier"]
            line = f"{mark}{carrier_list}: {name} | {STATUS_LABELS.get(p['status'], p['status'])}{muted}"
            if len("\n".join(result)) + len(line) > 3700:
                break
            result.append(line)
        if len(items) > maximum:
            result.append(f"... and {len(items) - maximum} more")
        if len(result) == 2:
            result.append("No active parcels.")
        return "\n".join(result)

    def pickups(self, config):
        return [
            p for p in self.packages.values()
            if p.get("status") == "at_pickup_point"
            and p.get("carrier", "").lower() not in {
                c.strip().lower() for c in str(config.get("exclude_carriers", "")).split(",") if c.strip()
            }
        ]
