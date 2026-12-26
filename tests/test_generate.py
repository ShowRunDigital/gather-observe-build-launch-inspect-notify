import shutil
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import generate  # noqa: E402

SOURCES = ("roles", "packs", "policies", "fragments", "models.json", "VERSION")


def copy_sources(dest):
    """A scratch copy of the source files only (no generated output)."""
    for name in SOURCES:
        src = REPO / name
        if src.is_dir():
            shutil.copytree(src, dest / name)
        else:
            shutil.copy(src, dest / name)


class ScratchRepo(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        copy_sources(self.root)

    def add_pack(self, name="demo", body="Pack body.\n"):
        d = self.root / "packs" / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "PACK.md").write_text(
            f'---\nname: "{name}"\ndescription: "A demo pack."\nupdated: "2026-12-09"\n---\n{body}', encoding="utf-8"
        )


class TestRepositoryIsInSync(unittest.TestCase):
    def test_committed_adapters_match_the_sources(self):
        # The drift guard for this repository: edit a source, forget to regenerate, and this fails.
        self.assertEqual(generate.drift(REPO), [])

    def test_every_role_has_both_adapters(self):
        out = generate.render_all(REPO)
        roles = {p.stem for p in (REPO / "roles").glob("*.md")}
        self.assertTrue(roles)  # collect loosely, assert strictly: something must exist
        for role in roles:
            self.assertIn(f".claude/agents/{role}.md", out)
            self.assertIn(f".codex/agents/{role}.toml", out)


class TestRendering(unittest.TestCase):
    def setUp(self):
        self.out = generate.render_all(REPO)

    def test_claude_agent_has_exact_model_and_mapped_tools(self):
        text = self.out[".claude/agents/builder.md"]
        self.assertIn("model: claude-sonnet-5-5\n", text)
        self.assertIn("tools: Read, Grep, Glob, Edit, Write, Bash, Skill\n", text)
        self.assertNotIn("inherit", text.split("---")[1])

    def test_gatherer_has_web_but_no_shell_or_edit(self):
        head = self.out[".claude/agents/gatherer.md"].split("---")[1]
        self.assertIn("WebFetch", head)
        self.assertNotIn("Bash", head)
        self.assertNotIn("Edit", head)

    def test_quality_gates_only_for_roles_with_a_shell(self):
        self.assertIn("### Quality gates", self.out[".claude/agents/builder.md"])
        self.assertIn("### Quality gates", self.out[".claude/agents/inspector.md"])
        self.assertNotIn("### Quality gates", self.out[".claude/agents/gatherer.md"])
        self.assertIn("## Shared policies", self.out[".claude/agents/gatherer.md"])
        self.assertIn("### Human approvals", self.out[".claude/agents/gatherer.md"])

    def test_fragments_are_spliced_and_no_reference_is_left(self):
        for rel, text in self.out.items():
            self.assertNotIn("{{fragment:", text, rel)
        self.assertIn("**Report contract.**", self.out[".claude/agents/inspector.md"])
        self.assertIn("ISSUE: <owner/repo#N", self.out[".claude/agents/builder.md"])

    def test_codex_agent_is_valid_toml_with_exact_keys(self):
        for rel, text in self.out.items():
            if rel.endswith(".toml"):
                data = tomllib.loads(text)
                self.assertLessEqual({"name", "description", "model", "developer_instructions"}, set(data), rel)
                self.assertLessEqual(set(data), {"name", "description", "model", "developer_instructions", "features"})
                self.assertIn("Codex capability notes", data["developer_instructions"])

    def test_codex_agents_pin_the_model_of_their_tier(self):
        models = generate.load_models(REPO)
        for role in generate.load_roles(REPO):
            data = tomllib.loads(self.out[f".codex/agents/{role['name']}.toml"])
            self.assertEqual(data["model"], models[role["tier"]]["openai"], role["name"])
            self.assertNotIn("TODO", data["model"])

    def test_codex_shell_is_off_only_for_the_gatherer(self):
        gatherer = tomllib.loads(self.out[".codex/agents/gatherer.toml"])
        self.assertEqual(gatherer["features"], {"shell_tool": False})
        self.assertIn("report that under OPEN", gatherer["developer_instructions"])
        for role in ("builder", "inspector"):
            self.assertNotIn("features", tomllib.loads(self.out[f".codex/agents/{role}.toml"]))

    def test_every_output_is_owned_and_lf_only(self):
        for rel, text in self.out.items():
            self.assertTrue(generate.is_owned(text), rel)
            self.assertNotIn("\r", text, rel)


class TestDriftGuard(ScratchRepo):
    def test_fresh_write_then_check_is_clean(self):
        generate.write(self.root)
        self.assertEqual(generate.drift(self.root), [])

    def test_hand_edit_is_detected_and_not_silently_kept(self):
        generate.write(self.root)
        target = self.root / ".claude/agents/builder.md"
        target.write_text(target.read_text(encoding="utf-8") + "\nextra line\n", encoding="utf-8")
        self.assertEqual(generate.drift(self.root), ["differs: .claude/agents/builder.md"])
        with self.assertRaises(generate.GenerateError):  # hand-edited file: refuse to overwrite
            generate.write(self.root)

    def test_source_change_without_regenerating_is_detected(self):
        generate.write(self.root)
        (self.root / "policies/human-approvals.md").write_text("# Human approvals\n\n- changed\n", encoding="utf-8")
        self.assertTrue(any(p.startswith("differs:") for p in generate.drift(self.root)))

    def test_removed_pack_leaves_a_stale_file_that_write_deletes(self):
        self.add_pack()
        generate.write(self.root)
        self.assertTrue((self.root / ".claude/skills/pack-demo/SKILL.md").is_file())
        shutil.rmtree(self.root / "packs/demo")
        self.assertIn("stale: .claude/skills/pack-demo/SKILL.md", generate.drift(self.root))
        generate.write(self.root)
        self.assertFalse((self.root / ".claude/skills/pack-demo").exists())
        self.assertEqual(generate.drift(self.root), [])

    def test_hand_written_file_in_a_generated_dir_is_never_deleted(self):
        generate.write(self.root)
        mine = self.root / ".claude/agents/mine.md"
        mine.write_text("my own agent\n", encoding="utf-8")
        self.assertTrue(any("hand-written" in p for p in generate.drift(self.root)))
        with self.assertRaises(generate.GenerateError):
            generate.write(self.root)
        self.assertTrue(mine.is_file())

    def test_pack_becomes_a_skill_for_both_hosts(self):
        self.add_pack()
        out = generate.render_all(self.root)
        self.assertEqual(out[".claude/skills/pack-demo/SKILL.md"], out[".agents/skills/pack-demo/SKILL.md"])
        self.assertIn("name: pack-demo", out[".claude/skills/pack-demo/SKILL.md"])


class TestSourceValidation(ScratchRepo):
    def role_file(self):
        return self.root / "roles" / "builder.md"

    def test_unknown_fragment_fails(self):
        f = self.role_file()
        f.write_text(f.read_text(encoding="utf-8") + "\n{{fragment:nope}}\n", encoding="utf-8")
        with self.assertRaisesRegex(generate.GenerateError, "unknown fragment"):
            generate.render_all(self.root)

    def test_unknown_capability_fails(self):
        f = self.role_file()
        f.write_text(f.read_text(encoding="utf-8").replace('"skills"]', '"root"]', 1), encoding="utf-8")
        with self.assertRaisesRegex(generate.GenerateError, "tools must be a list"):
            generate.render_all(self.root)

    def test_duplicate_frontmatter_key_fails(self):
        f = self.role_file()
        f.write_text(f.read_text(encoding="utf-8").replace("---\n", '---\ntier: "cheap"\n', 1), encoding="utf-8")
        with self.assertRaisesRegex(generate.GenerateError, "duplicate"):
            generate.render_all(self.root)

    def test_name_must_match_file(self):
        f = self.role_file()
        f.write_text(f.read_text(encoding="utf-8").replace('name: "builder"', 'name: "other"', 1), encoding="utf-8")
        with self.assertRaisesRegex(generate.GenerateError, "must match the file name"):
            generate.render_all(self.root)

    def test_triple_quote_would_break_toml_and_is_refused(self):
        f = self.role_file()
        f.write_text(f.read_text(encoding="utf-8") + "\nbad ''' text\n", encoding="utf-8")
        with self.assertRaisesRegex(generate.GenerateError, "three single quotes"):
            generate.render_all(self.root)

    def test_tier_without_a_claude_model_fails(self):
        (self.root / "models.json").write_text('{"schema": 1, "tiers": {"standard": {}}}', encoding="utf-8")
        with self.assertRaisesRegex(generate.GenerateError, "no claude model"):
            generate.render_all(self.root)

    def test_body_quoting_the_marker_text_is_refused(self):
        self.add_pack(body="Generated by scripts/generate.py\n")
        with self.assertRaisesRegex(generate.GenerateError, "marker text"):
            generate.render_all(self.root)


if __name__ == "__main__":
    unittest.main()
