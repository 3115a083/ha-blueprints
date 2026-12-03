"""Static contract tests for the standalone Parcel Automation Manager."""
from pathlib import Path
import re
import unittest

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / "blueprints/automation/parcel_automation_manager/parcel_automation_manager.yaml"


class Loader(yaml.SafeLoader):
    pass


Loader.add_constructor("!input", lambda loader, node: "!input " + loader.construct_scalar(node))


class ParcelManagerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = FILE.read_text(encoding="utf-8")
        cls.blueprint = yaml.load(cls.raw, Loader=Loader)
        cls.inputs = {
            k: v
            for section in cls.blueprint["blueprint"]["input"].values()
            for k, v in section["input"].items()
        }

    def test_is_standalone_and_has_updatable_source_url(self):
        meta = self.blueprint["blueprint"]
        self.assertEqual("📦 Parcel Automation Manager", meta["name"])
        self.assertEqual(meta["domain"], "automation")
        self.assertEqual(meta["homeassistant"]["min_version"], "2026.11.0")
        self.assertEqual(meta["source_url"],
                         "https://github.com/3115a083/ha-blueprints/blob/main/"
                         "blueprints/automation/parcel_automation_manager/"
                         "parcel_automation_manager.yaml")
        self.assertNotIn("action: parcel_automation_manager.", self.raw)
        self.assertNotIn("shell_command", self.raw)
        self.assertNotIn("python_script", self.raw)

    def test_input_references_and_jinja_parse(self):
        referenced = set(re.findall(r"!input\s+([a-z0-9_]+)", self.raw))
        self.assertFalse(referenced - self.inputs.keys())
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
        visit(self.blueprint)

    def test_channels_are_independently_configurable_and_safe_by_default(self):
        self.assertIs(self.inputs["native_enabled"]["default"], True)
        self.assertEqual(self.inputs["notify_entities"]["default"], [])
        self.assertEqual(self.inputs["telegram_mode"]["default"], "disabled")
        self.assertEqual(self.inputs["telegram_chat_id"]["default"], 0)
        self.assertEqual(self.inputs["summary_id_helper"]["default"],
                         "input_text.parcel_manager_summary_placeholder")
        self.assertEqual(self.inputs["mute_helper"]["default"],
                         "input_text.parcel_manager_muted_placeholder")
        self.assertEqual(self.inputs["last_event_helper"]["default"],
                         "input_text.parcel_manager_last_event_placeholder")
        self.assertEqual(
            self.inputs["notify_entities"]["selector"]["entity"]["filter"],
            [{"domain": "notify"}])

    def test_native_notify_service_uses_real_ha_target(self):
        def walk(value):
            if isinstance(value, dict):
                if value.get("action") == "notify.send_message":
                    yield value
                for nested in value.values():
                    yield from walk(nested)
            elif isinstance(value, list):
                for nested in value:
                    yield from walk(nested)

        send_actions = list(walk(self.blueprint["actions"]))
        self.assertEqual(len(send_actions), 2)
        for action in send_actions:
            self.assertEqual(action["target"]["entity_id"], "!input notify_entities")
            self.assertNotIn("entity_id", action["data"])
            self.assertTrue(action["continue_on_error"])

    def test_canonical_event_types_and_delivered_independent(self):
        triggers = self.blueprint["triggers"]
        events = {x["event_type"] for x in triggers if x["trigger"] == "event"}
        self.assertEqual(events, {
            "parcel_aggregator_parcel_registered",
            "parcel_aggregator_parcel_status_changed",
            "parcel_aggregator_parcel_delivered",
            "parcel_aggregator_parcel_delivery_time_changed",
            "parcel_aggregator_outgoing_parcel_status_changed",
            "parcel_aggregator_outgoing_parcel_delivered",
        })
        self.assertEqual(self.raw.count("action: notify.send_message"), 2)
        self.assertGreaterEqual(self.raw.count("action: telegram_bot.send_message"), 3)
        self.assertEqual(self.raw.count("action: telegram_bot.edit_message"), 1)
        self.assertEqual(self.blueprint["mode"], "queued")
        self.assertLessEqual(self.blueprint["max"], 30)

    def test_no_automatic_fuzzy_matching_or_telegram_callback(self):
        self.assertNotIn("telegram_callback", self.raw)
        self.assertNotIn("inline_keyboard:", self.raw)
        self.assertNotIn("telegram_bot.delete_message", self.raw)
        self.assertIn("event_signature:", self.raw)
        self.assertIn("input_text.set_value", self.raw)
        self.assertIn("states(muted_helper)", self.raw)
        self.assertIn("summary_unchanged:", self.raw)


if __name__ == "__main__":
    unittest.main()
