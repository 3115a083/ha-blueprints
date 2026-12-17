"""Protect the published blueprint input contract against accidental reimport regressions.

Requires Git history for the reviewed baseline. A deliberate compatibility
migration must update this baseline in a reviewed change with migration tests.
Selector definitions are conservatively compared in full: UI-only changes
can be reviewed explicitly rather than silently accepting a narrowed schema.
"""
from pathlib import Path
import subprocess
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
BASELINE = "6b7409b4263dcb8839b8ff8b1f9de71d15524ba9"
FOLDER = "blueprints/automation"


class Loader(yaml.SafeLoader):
    pass


Loader.add_constructor("!input", lambda loader, node: ("!input", loader.construct_scalar(node)))


def git(*args):
    return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True)


def inputs(meta):
    flattened = {}
    for key, spec in meta["input"].items():
        fields = spec.get("input") if isinstance(spec, dict) else None
        for name, field in (fields.items() if isinstance(fields, dict) else [(key, spec)]):
            if name in flattened:
                raise AssertionError(f"Duplicate blueprint input {name}")
            flattened[name] = field
    return flattened


class ReimportCompatibilityTests(unittest.TestCase):
    def test_existing_blueprint_paths_and_input_contracts(self):
        paths = [path for path in git("ls-tree", "-r", "--name-only", BASELINE, "--", FOLDER).splitlines()
                 if path.endswith(".yaml")]
        self.assertTrue(paths, "Reviewed baseline must contain published blueprints")
        for path in paths:
            with self.subTest(path=path):
                self.assertTrue((ROOT / path).is_file(), "Published import path removed")
                old = yaml.load(git("show", f"{BASELINE}:{path}"), Loader=Loader)["blueprint"]
                new = yaml.load((ROOT / path).read_text(encoding="utf-8"), Loader=Loader)["blueprint"]
                self.assertEqual(old.get("source_url"), new.get("source_url"))
                self.assertEqual(old.get("domain"), new.get("domain"))
                previous, current = inputs(old), inputs(new)
                self.assertEqual(set(previous) - set(current), set(), "Existing input removed or renamed")
                for name, spec in previous.items():
                    with self.subTest(input=name):
                        self.assertEqual(spec.get("selector"), current[name].get("selector"),
                                         "Existing selector contract changed; review migration")
                        self.assertEqual("default" in spec, "default" in current[name])
                        if "default" in spec:
                            self.assertEqual(spec["default"], current[name]["default"],
                                             "Existing default changed; review migration")
                for name in set(current) - set(previous):
                    self.assertIn("default", current[name], f"New input {name} has no compatible default")


if __name__ == "__main__":
    unittest.main()
