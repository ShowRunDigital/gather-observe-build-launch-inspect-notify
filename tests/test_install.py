import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import generate  # noqa: E402
import install as inst  # noqa: E402

SOURCES = ("roles", "packs", "policies", "fragments", "templates", ".claude", ".codex", ".agents")


def tree(root):
    """Every path under root with its bytes, so a test can prove nothing changed."""
    out = {}
    for p in sorted(Path(root).rglob("*")):
        out[p.relative_to(root).as_posix()] = p.read_bytes() if p.is_file() else None
    return out


class InstallBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.target = Path(self._tmp.name) / "project"
        self.target.mkdir()

    def run_install(self, *args, target=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = inst.main(["--target", str(target or self.target), *args])
        return code, out.getvalue(), err.getvalue()

    def installed(self, *args):
        code, _, err = self.run_install("--apply", *args)
        self.assertEqual(code, 0, err)

    def manifest(self):
        return json.loads((self.target / inst.MANIFEST).read_text(encoding="utf-8"))

    def block_text(self):
        return inst.warchief_body(REPO)


class Preview(InstallBase):
    def test_preview_writes_nothing(self):
        before = tree(self.target)
        code, out, _ = self.run_install()
        self.assertEqual(code, 0)
        self.assertIn("preview only", out)
        self.assertEqual(tree(self.target), before)
        self.assertEqual(before, {})

    def test_status_is_read_only_and_reports_not_current_before_install(self):
        code, _, _ = self.run_install("--status")
        self.assertEqual(code, 3)
        self.assertEqual(tree(self.target), {})


class Apply(InstallBase):
    def test_apply_writes_exactly_the_generated_claude_files_and_a_block(self):
        self.installed()
        rendered = generate.render_all(REPO)
        want = {rel: text for rel, text in rendered.items() if rel.startswith(".claude/")}
        self.assertTrue(want)
        for rel, text in want.items():
            self.assertEqual((self.target / rel).read_bytes(), text.encode("utf-8"), rel)
        self.assertFalse((self.target / ".codex").exists())
        self.assertFalse((self.target / "AGENTS.md").exists())
        claude = (self.target / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("<!-- goblin-warchief:begin release ", claude)
        self.assertIn(self.block_text(), claude)
        self.assertEqual(set(self.manifest()["files"]), set(want))

    def test_both_adapters_install_codex_files_and_agents_md(self):
        self.installed("--adapter", "both")
        self.assertTrue((self.target / ".codex/agents/builder.toml").is_file())
        self.assertTrue((self.target / ".agents/skills/pack-python-scripting/SKILL.md").is_file())
        self.assertIn("goblin-warchief:begin", (self.target / "AGENTS.md").read_text(encoding="utf-8"))

    def test_the_second_apply_changes_nothing(self):
        self.installed()
        stamps = {p: p.stat().st_mtime_ns for p in self.target.rglob("*") if p.is_file()}
        code, out, _ = self.run_install("--apply")
        self.assertEqual(code, 0)
        self.assertIn("nothing to do", out)
        self.assertEqual(stamps, {p: p.stat().st_mtime_ns for p in self.target.rglob("*") if p.is_file()})

    def test_no_warchief_skips_the_instruction_file(self):
        self.installed("--no-warchief")
        self.assertFalse((self.target / "CLAUDE.md").exists())
        self.assertEqual(self.manifest()["blocks"], {})

    def test_the_block_leaves_the_template_comment_out(self):
        body = self.block_text()
        self.assertNotIn("Template. Not an agent file", body)
        self.assertTrue(body.startswith("# The Warchief"))

    def test_existing_instruction_text_is_kept_and_the_block_is_appended(self):
        (self.target / "CLAUDE.md").write_text("# My rules\n\nBe kind.", encoding="utf-8")
        self.installed()
        text = (self.target / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# My rules\n\nBe kind.\n\n<!-- goblin-warchief:begin"))
        self.assertTrue(text.endswith("<!-- goblin-warchief:end -->\n"))

    def test_crlf_files_stay_crlf(self):
        (self.target / "CLAUDE.md").write_bytes(b"# Rules\r\n\r\nText\r\n")
        self.installed()
        raw = (self.target / "CLAUDE.md").read_bytes()
        self.assertNotRegex(raw, rb"(?<!\r)\n")
        self.assertTrue(raw.startswith(b"# Rules\r\n\r\nText\r\n"))
        code, out, _ = self.run_install("--apply")
        self.assertEqual(code, 0)
        self.assertIn("nothing to do", out)


class Collisions(InstallBase):
    def test_a_colliding_file_refuses_the_whole_install_and_writes_nothing(self):
        mine = self.target / ".claude/agents/builder.md"
        mine.parent.mkdir(parents=True)
        mine.write_text("my own builder\n", encoding="utf-8")
        (self.target / "CLAUDE.md").write_text("keep me\n", encoding="utf-8")
        before = tree(self.target)
        code, _, err = self.run_install("--apply")
        self.assertEqual(code, 3)
        self.assertIn("nothing was written", err)
        self.assertEqual(tree(self.target), before)

    def test_update_does_not_replace_a_file_this_tool_never_installed(self):
        mine = self.target / ".claude/agents/builder.md"
        mine.parent.mkdir(parents=True)
        mine.write_text("my own builder\n", encoding="utf-8")
        code, _, _ = self.run_install("--apply", "--update")
        self.assertEqual(code, 3)
        self.assertEqual(mine.read_text(encoding="utf-8"), "my own builder\n")

    def test_a_symlinked_directory_is_refused(self):
        real = Path(self._tmp.name) / "elsewhere"
        real.mkdir()
        try:
            os.symlink(real, self.target / ".claude", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available here")
        code, _, err = self.run_install("--apply")
        self.assertEqual(code, 3)
        self.assertEqual(list(real.iterdir()), [])
        self.assertIn("nothing was written", err)


class MoreRefusals(InstallBase):
    def test_a_regular_file_where_a_directory_belongs_is_refused_and_nothing_is_written(self):
        (self.target / ".claude").write_text("not a directory\n", encoding="utf-8")
        before = tree(self.target)
        code, out, err = self.run_install("--apply")
        self.assertEqual(code, 3)
        self.assertIn("is not a directory", out)
        self.assertEqual(tree(self.target), before)

    def test_a_file_that_appears_between_the_plan_and_the_write_is_not_overwritten(self):
        real = inst.build_plan
        rel = ".claude/agents/builder.md"

        def plan_then_create(*a, **kw):
            result = real(*a, **kw)
            (self.target / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.target / rel).write_bytes(b"created in the meantime\n")
            return result

        with mock.patch.object(inst, "build_plan", side_effect=plan_then_create):
            code, _, err = self.run_install("--apply")
        self.assertEqual(code, 3)
        self.assertIn("appeared while installing", err)
        self.assertEqual((self.target / rel).read_bytes(), b"created in the meantime\n")
        self.assertFalse((self.target / inst.MANIFEST).exists())

    @unittest.skipIf(
        os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs POSIX permissions, not root"
    )
    def test_an_unwritable_directory_is_refused_before_anything_is_written(self):
        skills = self.target / ".claude" / "skills"
        skills.mkdir(parents=True)
        skills.chmod(0o555)
        self.addCleanup(skills.chmod, 0o755)
        before = tree(self.target)
        code, out, err = self.run_install("--apply")
        self.assertEqual(code, 3)
        self.assertIn("not writable", out)
        self.assertEqual(tree(self.target), before)

    def test_a_failure_part_way_is_recorded_and_a_re_run_finishes_the_job(self):
        real = os.replace
        calls = {"n": 0}

        def flaky(src, dst):
            calls["n"] += 1
            if calls["n"] == 3:
                raise OSError("disk went away")
            return real(src, dst)

        with mock.patch.object(inst.os, "replace", side_effect=flaky):
            code, _, err = self.run_install("--apply")
        self.assertEqual(code, 1)
        self.assertIn("interrupted after 2 of", err)
        written = {rel for rel in self.manifest()["files"]}
        self.assertEqual(len(written), 2)
        for rel in written:
            self.assertTrue((self.target / rel).is_file())
        self.assertEqual([p for p in self.target.rglob("*") if p.name.endswith(".tmp")], [])
        code, _, err = self.run_install("--apply")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.run_install("--status")[0], 0)


class Manifest(InstallBase):
    def test_manifest_paths_that_leave_the_project_are_refused(self):
        (self.target / ".goblin").mkdir()
        for key in ("../outside.txt", "/etc/hosts", "a/../../b", "a\\b", "C:/x", "", "./a"):
            record = {"files": {key: "0" * 64}, "blocks": {}}
            (self.target / inst.MANIFEST).write_text(json.dumps(record), encoding="utf-8")
            code, _, err = self.run_install("--apply", "--update")
            self.assertEqual(code, 3, key)
            self.assertIn("outside the project", err, key)
        self.assertFalse((self.target / ".claude").exists())


class Update(InstallBase):
    def make_stale_file(self):
        self.installed()
        rel = ".claude/agents/builder.md"
        old = b"an older release of the builder\n"
        (self.target / rel).write_bytes(old)
        record = self.manifest()
        record["files"][rel] = inst.sha(old)
        (self.target / inst.MANIFEST).write_text(json.dumps(record), encoding="utf-8")
        return rel, old

    def test_a_stale_file_needs_update_and_is_then_replaced(self):
        rel, old = self.make_stale_file()
        code, _, err = self.run_install("--apply")
        self.assertEqual(code, 3)
        self.assertIn("earlier release", err)
        self.assertEqual((self.target / rel).read_bytes(), old)
        code, _, _ = self.run_install("--apply", "--update")
        self.assertEqual(code, 0)
        self.assertEqual((self.target / rel).read_bytes(), generate.render_all(REPO)[rel].encode("utf-8"))

    def test_a_file_you_edited_is_never_replaced(self):
        rel, _ = self.make_stale_file()
        (self.target / rel).write_bytes(b"edited by a person\n")
        code, _, _ = self.run_install("--apply", "--update")
        self.assertEqual(code, 3)
        self.assertEqual((self.target / rel).read_bytes(), b"edited by a person\n")

    def test_a_file_that_changes_between_the_plan_and_the_write_is_not_replaced(self):
        rel, _ = self.make_stale_file()
        real = inst.build_plan

        def plan_then_edit(*a, **kw):
            result = real(*a, **kw)
            (self.target / rel).write_bytes(b"changed in the meantime\n")
            return result

        with mock.patch.object(inst, "build_plan", side_effect=plan_then_edit):
            code, _, err = self.run_install("--apply", "--update")
        self.assertEqual(code, 3)
        self.assertIn("changed while installing", err)
        self.assertEqual((self.target / rel).read_bytes(), b"changed in the meantime\n")


class ApplyPlanGuards(InstallBase):
    def test_apply_plan_itself_refuses_a_stale_item_without_update(self):
        item = inst.Item("file", "x.md", "stale", "old", "new", inst.sha("new"), b"old")
        (self.target / "x.md").write_bytes(b"old")
        with self.assertRaises(inst.Refused):
            inst.apply_plan(self.target, [item], {"files": {}, "blocks": {}}, update=False)
        self.assertEqual((self.target / "x.md").read_bytes(), b"old")


class Blocks(InstallBase):
    def block(self, body, forged_sha=None):
        digest = forged_sha or inst.sha(body)
        return f"<!-- goblin-warchief:begin release 0.0.1 sha256:{digest} -->\n{body}\n{inst.BLOCK_END}\n"

    def test_a_stale_recorded_block_is_replaced_and_the_text_around_it_is_kept(self):
        old = "an older warchief"
        (self.target / "CLAUDE.md").write_text("before\n\n" + self.block(old) + "\nafter\n", encoding="utf-8")
        (self.target / ".goblin").mkdir()
        (self.target / inst.MANIFEST).write_text(
            json.dumps({"files": {}, "blocks": {"CLAUDE.md": inst.sha(old)}}), encoding="utf-8"
        )
        code, _, err = self.run_install("--apply")
        self.assertEqual(code, 3)
        self.assertIn("--update", err)
        self.installed("--update")
        text = (self.target / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("before\n\n"))
        self.assertTrue(text.endswith("\nafter\n"))
        self.assertIn(self.block_text(), text)
        self.assertNotIn("an older warchief", text)

    def test_a_block_with_no_record_is_left_alone_even_with_a_valid_hash(self):
        original = "before\n\n" + self.block("forged but self-consistent") + "after\n"
        (self.target / "CLAUDE.md").write_text(original, encoding="utf-8")
        code, _, _ = self.run_install("--apply", "--update")
        self.assertEqual(code, 3)
        self.assertEqual((self.target / "CLAUDE.md").read_text(encoding="utf-8"), original)

    def test_an_edited_block_is_refused(self):
        self.installed()
        path = self.target / "CLAUDE.md"
        path.write_text(path.read_text(encoding="utf-8").replace("# The Warchief", "# My Warchief"), encoding="utf-8")
        before = path.read_bytes()
        code, _, _ = self.run_install("--apply", "--update")
        self.assertEqual(code, 3)
        self.assertEqual(path.read_bytes(), before)

    def test_duplicated_or_broken_markers_are_unsafe(self):
        path = self.target / "CLAUDE.md"
        path.write_text(self.block("one") + self.block("two"), encoding="utf-8")
        self.assertEqual(self.run_install("--apply")[0], 3)
        path.write_text("text goblin-warchief: in prose\n", encoding="utf-8")
        self.assertEqual(self.run_install("--apply")[0], 3)

    def test_mixed_line_endings_binary_and_huge_files_are_unsafe(self):
        path = self.target / "CLAUDE.md"
        for data in (b"a\r\nb\nc\r\n", b"\xff\xfe\x00bad", b"x" * (inst.MAX_BYTES + 1)):
            path.write_bytes(data)
            self.assertEqual(self.run_install("--apply")[0], 3, data[:8])
            self.assertEqual(path.read_bytes(), data)


class Targets(InstallBase):
    def test_bad_targets_are_refused(self):
        self.assertEqual(self.run_install(target=self.target / "missing")[0], 3)
        self.assertEqual(self.run_install(target=REPO)[0], 3)
        self.assertEqual(self.run_install(target=REPO / "docs")[0], 3)
        self.assertEqual(self.run_install(target=Path(REPO.anchor))[0], 3)
        with mock.patch.object(Path, "home", return_value=self.target.resolve()):
            code, _, err = self.run_install()
        self.assertEqual(code, 3)
        self.assertIn("home", err)

    def test_an_invalid_manifest_is_refused(self):
        (self.target / ".goblin").mkdir()
        for bad in (
            "{not json",
            json.dumps({"files": [], "blocks": {}}),
            json.dumps({"files": {"a": 1}, "blocks": {}}),
        ):
            (self.target / inst.MANIFEST).write_text(bad, encoding="utf-8")
            self.assertEqual(self.run_install("--apply")[0], 3, bad)
        self.assertFalse((self.target / ".claude").exists())


class SourceChecks(InstallBase):
    def test_a_checkout_with_stale_generated_files_is_refused(self):
        src = Path(self._tmp.name) / "src"
        src.mkdir()
        for name in SOURCES:
            shutil.copytree(REPO / name, src / name)
        for name in ("models.json", "VERSION"):
            shutil.copy(REPO / name, src / name)
        self.assertEqual(generate.drift(src), [])
        with mock.patch.object(inst, "ROOT", src):
            self.assertEqual(self.run_install()[0], 0)
            (src / "roles" / "builder.md").write_text(
                (src / "roles" / "builder.md").read_text(encoding="utf-8") + "\nOne more line.\n", encoding="utf-8"
            )
            code, _, err = self.run_install("--apply")
        self.assertEqual(code, 3)
        self.assertIn("out of date", err)
        self.assertEqual(tree(self.target), {})


class Status(InstallBase):
    def test_status_is_zero_when_current_and_three_when_a_file_goes_missing(self):
        self.installed()
        before = tree(self.target)
        self.assertEqual(self.run_install("--status")[0], 0)
        (self.target / ".claude/agents/builder.md").unlink()
        self.assertEqual(self.run_install("--status")[0], 3)
        self.assertNotIn(".claude/agents/builder.md", tree(self.target))
        self.assertEqual(set(before) - set(tree(self.target)), {".claude/agents/builder.md"})


class Atomic(InstallBase):
    def test_a_failed_rename_leaves_no_temp_file_and_reports_an_error(self):
        with mock.patch.object(inst.os, "replace", side_effect=OSError("disk full")):
            code, _, err = self.run_install("--apply")
        self.assertEqual(code, 1)
        self.assertIn("error", err)
        leftovers = [p for p in self.target.rglob("*") if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
