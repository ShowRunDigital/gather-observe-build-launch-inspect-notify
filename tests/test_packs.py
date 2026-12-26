import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import generate  # noqa: E402

REQUIRED_PACKS = {"python-scripting", "powershell-scripting", "swift"}


class TestPacks(unittest.TestCase):
    def setUp(self):
        self.packs = {p["name"]: p for p in generate.load_packs(REPO)}

    def test_the_starter_packs_exist(self):
        self.assertTrue(set(self.packs) >= REQUIRED_PACKS)

    def test_every_pack_says_when_to_load_it_and_how_to_verify(self):
        self.assertTrue(self.packs)  # collect loosely, assert strictly
        for name, pack in self.packs.items():
            self.assertIn("Load when", pack["description"], name)
            self.assertIn("## How to verify", pack["body"], name)

    def test_every_pack_becomes_a_skill_for_both_hosts(self):
        out = generate.render_all(REPO)
        for name in self.packs:
            self.assertIn(f".claude/skills/pack-{name}/SKILL.md", out)
            self.assertIn(f".agents/skills/pack-{name}/SKILL.md", out)

    def test_the_dry_run_rule_is_present_in_each_scripting_pack(self):
        self.assertIn("--dry-run", self.packs["python-scripting"]["body"])
        self.assertIn("-WhatIf", self.packs["powershell-scripting"]["body"])
        self.assertIn("--dry-run", self.packs["swift"]["body"])

    def test_packs_hold_no_real_looking_hosts_or_home_paths(self):
        for name, pack in self.packs.items():
            for bad in ("/Users/", "/home/", "C:\\Users\\"):
                self.assertNotIn(bad, pack["body"], f"{name}: {bad}")


if __name__ == "__main__":
    unittest.main()
