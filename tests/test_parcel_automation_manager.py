"""Parcel Automation Manager: conservative dedup, mute, formatting and YAML tests."""
from __future__ import annotations

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import copy
import unittest

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
LOGIC = ROOT / "custom_components/parcel_automation_manager/logic.py"
YAML = ROOT / "blueprints/automation/parcel_automation_manager/parcel_automation_manager.yaml"
spec = spec_from_file_location("parcel_manager_logic_for_tests", LOGIC)
logic = module_from_spec(spec)
spec.loader.exec_module(logic)


class Loader(yaml.SafeLoader):
    pass


Loader.add_constructor("!input",
                       lambda loader, node: "!input " + loader.construct_scalar(node))


def parcel(carrier="Amazon", barcode="TRACK123", status="registered", **kwargs):
    return {
        "carrier": carrier, "barcode": barcode, "sender": "Amazon Store",
        "status": status, "planned_from": "2026-12-03T11:00:00+01:00",
        "url": "https://example.com/track",
        **kwargs,
    }


DEFAULT_CONFIG = {
    "events": ["new", "in_transit", "delivered", "eta_changed", "problem"],
    "dedup_hours": 24, "emojis": True, "redact": False,
}


class ParcelLogicTests(unittest.TestCase):
    def setUp(self):
        self.ledger = logic.ParcelLedger()

    def test_exact_barcode_merges_amazon_and_dhl_and_dedups_registration(self):
        first = self.ledger.event("registered", parcel(), DEFAULT_CONFIG, now=1000)
        second = self.ledger.event(
            "registered", parcel(carrier="DHL", barcode="track123"),
            DEFAULT_CONFIG, now=1001)
        self.assertTrue(first["should_notify"])
        self.assertFalse(second["should_notify"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(len(self.ledger.packages), 1)
        self.assertEqual(set(second["parcel"]["carriers"]), {"Amazon", "DHL"})

    def test_same_sender_and_delivery_date_different_tracking_are_never_deduped(self):
        a = self.ledger.event("registered", parcel(barcode="AMZ1"), DEFAULT_CONFIG, now=1000)
        b = self.ledger.event("registered", parcel(carrier="DHL", barcode="DHL2"), DEFAULT_CONFIG, now=1001)
        self.assertTrue(a["should_notify"])
        self.assertTrue(b["should_notify"])
        self.assertEqual(len(self.ledger.packages), 2)

    def test_user_verified_link_merges_different_codes(self):
        self.ledger.event("registered", parcel(barcode="AMZ1"), DEFAULT_CONFIG, now=1000)
        self.ledger.event("registered", parcel(carrier="DHL", barcode="DHL2"), DEFAULT_CONFIG, now=1001)
        self.assertTrue(self.ledger.link("AMZ1", "DHL2"))
        self.assertEqual(len(self.ledger.packages), 1)
        result = self.ledger.event("registered", parcel(carrier="DHL", barcode="DHL2"),
                                   DEFAULT_CONFIG, now=1002)
        self.assertFalse(result["should_notify"])
        self.assertEqual(set(result["parcel"]["carriers"]), {"Amazon", "DHL"})

    def test_status_event_and_final_delivered_are_independent(self):
        self.ledger.event("registered", parcel(), DEFAULT_CONFIG, now=100)
        changed = self.ledger.event(
            "status", parcel(status="in_transit", new_status="in_transit"),
            DEFAULT_CONFIG, now=200)
        delivered = self.ledger.event("delivered", parcel(), DEFAULT_CONFIG, now=300)
        self.assertEqual(changed["option"], "in_transit")
        self.assertTrue(changed["should_notify"])
        self.assertTrue(delivered["should_notify"])
        self.assertEqual(delivered["parcel"]["status"], "delivered")

    def test_repeat_status_is_idempotent_under_window(self):
        incoming = parcel(status="in_transit", new_status="in_transit")
        a = self.ledger.event("status", incoming, DEFAULT_CONFIG, now=500)
        b = self.ledger.event("status", incoming, DEFAULT_CONFIG, now=510)
        c = self.ledger.event("status", incoming, DEFAULT_CONFIG, now=500 + 25 * 3600)
        self.assertTrue(a["should_notify"])
        self.assertFalse(b["should_notify"])
        self.assertTrue(c["should_notify"])

    def test_unselected_event_is_still_bookkept(self):
        cfg = DEFAULT_CONFIG | {"events": ["problem"]}
        outcome = self.ledger.event("registered", parcel(), cfg, now=100)
        self.assertFalse(outcome["should_notify"])
        self.assertIn("TRACK123", self.ledger.packages)

    def test_mute_forever_and_delivery_unmute(self):
        self.ledger.event("registered", parcel(), DEFAULT_CONFIG, now=100)
        self.assertTrue(self.ledger.mute("track123", "24h", now=120))
        self.assertTrue(self.ledger.is_muted("TRACK123", now=130))
        self.assertFalse(self.ledger.is_muted("TRACK123", now=100000))
        self.ledger.mute("track123", "until_delivered")
        status = self.ledger.event("status", parcel(status="in_transit", new_status="in_transit"),
                                   DEFAULT_CONFIG, now=200)
        self.assertFalse(status["should_notify"])
        delivered = self.ledger.event("delivered", parcel(), DEFAULT_CONFIG, now=300)
        self.assertFalse(delivered["should_notify"], "24h mute remains valid")
        self.ledger.mute("track123", "unmute", now=300)
        self.assertFalse(self.ledger.is_muted("TRACK123", now=301))
        self.ledger.mute("track123", "forever")
        self.assertTrue(self.ledger.is_muted("TRACK123"))
        self.ledger.mute("track123", "unmute")
        self.assertFalse(self.ledger.is_muted("TRACK123"))

    def test_until_delivered_mute_allows_delivered_update(self):
        self.ledger.event("registered", parcel(), DEFAULT_CONFIG, now=100)
        self.ledger.mute("TRACK123", "until_delivered")
        delivered = self.ledger.event("delivered", parcel(), DEFAULT_CONFIG, now=200)
        self.assertTrue(delivered["should_notify"])

    def test_tokens_are_unambiguous_and_unknown_callbacks_rejected(self):
        self.ledger.event("registered", parcel(), DEFAULT_CONFIG, now=100)
        token = self.ledger.token("TRACK123")
        self.assertEqual(self.ledger.find_by_token(token), "TRACK123")
        self.assertIsNone(self.ledger.find_by_token("bogus"))
        self.assertIsNone(self.ledger.find_by_token("abcdef12345678' or True"))

    def test_missing_barcode_events_are_not_silently_discarded(self):
        a = self.ledger.event("registered", parcel(barcode=""), DEFAULT_CONFIG, now=100)
        b = self.ledger.event("registered", parcel(barcode=""), DEFAULT_CONFIG, now=101)
        self.assertTrue(a["should_notify"])
        self.assertTrue(b["should_notify"])
        self.assertEqual(len(self.ledger.packages), 2)
        self.assertIn("Not supplied", self.ledger.event_message(a, DEFAULT_CONFIG)[1])

    def test_sensor_snapshots_do_not_realert_or_regress_delivered(self):
        self.ledger.event("delivered", parcel(), DEFAULT_CONFIG, now=100)
        self.ledger.ingest_sensor([parcel(status="in_transit")], now=200)
        self.assertEqual(self.ledger.packages["TRACK123"]["status"], "delivered")
        self.assertEqual(len(self.ledger.packages["TRACK123"]["seen"]), 1)

    def test_emoji_switch_privacy_and_overview_mutes(self):
        result = self.ledger.event("registered", parcel(contents="Shoes"),
                                   DEFAULT_CONFIG, now=100)
        title, message = self.ledger.event_message(result, DEFAULT_CONFIG)
        self.assertIn("📦", title)
        self.assertIn("Sender", message)
        title2, msg2 = self.ledger.event_message(
            result, DEFAULT_CONFIG | {"emojis": False, "redact": True})
        self.assertNotIn("📦", title2)
        self.assertNotIn("Sender", msg2)
        self.assertNotIn("Contents", msg2)
        self.ledger.mute("TRACK123", "forever")
        self.assertIn("[muted]", self.ledger.overview(DEFAULT_CONFIG, now=100))

    def test_overview_retains_only_recent_delivery_and_limits(self):
        self.ledger.event("delivered", parcel(), DEFAULT_CONFIG, now=100)
        self.assertIn("TRACK123", self.ledger.overview(
            DEFAULT_CONFIG | {"delivered_hours": 1}, now=101))
        self.assertNotIn("TRACK123", self.ledger.overview(
            DEFAULT_CONFIG | {"delivered_hours": 1}, now=7200))

    def test_persistent_snapshot_and_muting_survive_reload(self):
        self.ledger.event("registered", parcel(), DEFAULT_CONFIG, now=100)
        self.ledger.mute("TRACK123", "forever")
        loaded = logic.ParcelLedger(copy.deepcopy(self.ledger.snapshot()))
        self.assertTrue(loaded.is_muted("TRACK123"))
        self.assertTrue(loaded.event("registered", parcel(), DEFAULT_CONFIG,
                                     now=110)["duplicate"])

    def test_quiet_hours_with_midnight(self):
        self.assertTrue(logic.within_quiet_hours("22:00", "07:00", "23:59"))
        self.assertTrue(logic.within_quiet_hours("22:00", "07:00", "06:59"))
        self.assertFalse(logic.within_quiet_hours("22:00", "07:00", "07:00"))
        self.assertFalse(logic.within_quiet_hours("22:00", "22:00", "23:00"))

    def test_registered_and_eta_event_fields(self):
        cfg = DEFAULT_CONFIG
        self.ledger.event("registered", parcel(), cfg, now=100)
        result = self.ledger.event(
            "eta",
            parcel(new_planned_from="2026-12-04T12:00:00+01:00"),
            cfg, now=200)
        self.assertTrue(result["should_notify"])
        self.assertEqual(result["option"], "eta_changed")
        self.assertEqual(result["parcel"]["planned_from"],
                         "2026-12-04T12:00:00+01:00")


class ParcelBlueprintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = YAML.read_text(encoding="utf-8")
        cls.data = yaml.load(cls.text, Loader=Loader)
        cls.inputs = {
            k: v for group in cls.data["blueprint"]["input"].values()
            for k, v in group["input"].items()
        }

    def test_blueprint_has_conservative_defaults_and_native_telegram_channels(self):
        self.assertIs(self.inputs["native_enabled"]["default"], True)
        self.assertIs(self.inputs["telegram_enabled"]["default"], False)
        self.assertEqual(self.inputs["telegram_chat_id"]["default"], 0)
        self.assertEqual(self.inputs["telegram_mode"]["default"], "summary")
        self.assertIs(self.inputs["emojis"]["default"], True)
        self.assertIs(self.inputs["telegram_delete_completed"]["default"], False)
        self.assertEqual(
            self.inputs["native_notify_entities"]["selector"]["entity"]["filter"],
            [{"domain": "notify"}],
        )

    def test_all_input_references_and_templates_parse(self):
        import re
        inputs = set(re.findall(r"!input\s+([a-z0-9_]+)", self.text))
        self.assertFalse(inputs - self.inputs.keys())
        env = jinja2.Environment()
        def visit(item):
            if isinstance(item, dict):
                for v in item.values():
                    visit(v)
            elif isinstance(item, list):
                for v in item:
                    visit(v)
            elif isinstance(item, str) and ("{{" in item or "{%" in item):
                env.parse(item)
        visit(self.data)

    def test_canonical_event_types_and_one_processing_point(self):
        trigger_types = {
            x.get("event_type") for x in self.data["triggers"]
            if x["trigger"] == "event"
        }
        self.assertEqual(trigger_types, {
            "parcel_aggregator_parcel_registered",
            "parcel_aggregator_parcel_status_changed",
            "parcel_aggregator_parcel_delivered",
            "parcel_aggregator_parcel_delivery_time_changed",
            "parcel_aggregator_outgoing_parcel_status_changed",
            "parcel_aggregator_outgoing_parcel_delivered",
        })
        self.assertEqual(self.text.count("action: parcel_automation_manager.process"), 1)
        self.assertEqual(self.text.count("action: parcel_automation_manager.telegram_callback"), 1)
        self.assertNotIn("shell_command", self.text)
        self.assertNotIn("seconds: \"/1\"", self.text)


if __name__ == "__main__":
    unittest.main()
