import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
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


class HardenBase(InstallBase):
    def settings(self):
        return json.loads((self.target / ".claude" / "settings.json").read_text(encoding="utf-8"))

    def guard_entries(self, settings=None):
        settings = settings or self.settings()
        return [
            e
            for e in settings.get("hooks", {}).get("PreToolUse", [])
            if any("goblin_guard.py" in h.get("command", "") for h in e.get("hooks", []))
        ]

    def write_settings(self, data):
        path = self.target / ".claude" / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


class Harden(HardenBase):
    def test_preview_writes_nothing_and_names_every_hardening_item(self):
        code, out, _ = self.run_install("--harden")
        self.assertEqual(code, 0)
        self.assertEqual(tree(self.target), {})
        for rel in list(inst.HARDEN_COPIES) + [".gitignore", ".claude/settings.json"]:
            self.assertIn(rel, out)

    def test_without_the_flag_none_of_it_is_installed(self):
        self.installed()
        self.assertFalse((self.target / ".goblin" / "bin").exists())
        self.assertFalse((self.target / ".githooks").exists())
        self.assertFalse((self.target / ".gitignore").exists())
        self.assertFalse((self.target / ".claude" / "settings.json").exists())

    def test_apply_copies_each_file_byte_for_byte_from_its_source(self):
        self.installed("--harden")
        for rel, src in inst.HARDEN_COPIES.items():
            want = (REPO / src).read_bytes().decode("utf-8").replace("\r\n", "\n").encode("utf-8")
            self.assertEqual((self.target / rel).read_bytes(), want, rel)

    @unittest.skipIf(sys.platform == "win32", "no execute bit on Windows")
    def test_the_pre_commit_hook_is_executable_and_the_scripts_are_not_forced_to_be(self):
        self.installed("--harden")
        self.assertTrue((self.target / ".githooks" / "pre-commit").stat().st_mode & 0o111)
        self.assertFalse((self.target / ".goblin" / "bin" / "secret_scan.py").stat().st_mode & 0o111)

    def test_settings_hold_the_guard_hook_in_warn_mode_and_every_deny_rule(self):
        self.installed("--harden")
        settings = self.settings()
        entries = self.guard_entries(settings)
        self.assertEqual(len(entries), 1)
        command = entries[0]["hooks"][0]["command"]
        self.assertIn('"$CLAUDE_PROJECT_DIR/.goblin/bin/goblin_guard.py" --mode warn', command)
        self.assertEqual(settings["permissions"]["deny"], inst.DENY_RULES)

    def test_deny_rules_are_well_formed_and_name_no_real_path(self):
        self.assertEqual(len(inst.DENY_RULES), len(set(inst.DENY_RULES)))
        for rule in inst.DENY_RULES:
            self.assertRegex(rule, r"^(Read|Bash)\(.+\)$", rule)
            self.assertNotRegex(rule, r"/(Users|home)/|[A-Za-z]:\\", rule)
        for must in ("Bash(git push --force:*)", "Bash(gh pr merge:*)", "Read(./.env)"):
            self.assertIn(must, inst.DENY_RULES)

    def test_the_manifest_records_files_and_the_gitignore_block_but_not_settings(self):
        self.installed("--harden")
        record = self.manifest()
        for rel in inst.HARDEN_COPIES:
            self.assertIn(rel, record["files"])
        self.assertIn(".gitignore", record["blocks"])
        self.assertNotIn(".claude/settings.json", record["files"])
        self.assertNotIn(".claude/settings.json", record["blocks"])

    def test_a_second_apply_changes_nothing_and_status_is_current(self):
        self.installed("--harden")
        before = tree(self.target)
        code, out, _ = self.run_install("--harden", "--apply")
        self.assertEqual(code, 0)
        self.assertIn("nothing to do", out)
        self.assertEqual(tree(self.target), before)
        self.assertEqual(self.run_install("--harden", "--status")[0], 0)

    def test_status_with_the_flag_is_not_current_for_a_plain_install(self):
        self.installed()
        self.assertEqual(self.run_install("--status")[0], 0)
        self.assertEqual(self.run_install("--harden", "--status")[0], 3)

    def test_the_gitignore_block_keeps_what_was_there_and_is_not_duplicated(self):
        (self.target / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
        self.installed("--harden")
        self.installed("--harden")
        text = (self.target / ".gitignore").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("node_modules/\n"))
        self.assertEqual(text.count("goblin-gitignore:begin"), 1)
        for pattern in (".env", "*.pem", "id_rsa*", ".goblin-state/", ".claude/settings.json.bak-*"):
            self.assertIn(pattern, text.split("\n"))

    @unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
    def test_a_strict_ruff_gate_skips_goblin_files_but_still_checks_the_project(self):
        self.installed("--harden")
        (self.target / "pyproject.toml").write_text('[tool.ruff.lint]\nselect = ["ALL"]\n', encoding="utf-8")
        (self.target / "own.py").write_text("import os\n", encoding="utf-8")
        done = subprocess.run(
            [shutil.which("ruff"), "check", "--no-cache", "--output-format", "concise", "."],
            cwd=self.target,
            capture_output=True,
            text=True,
        )
        self.assertIn("own.py", done.stdout)
        self.assertNotIn(".goblin", done.stdout)

    def test_a_crlf_gitignore_stays_crlf(self):
        (self.target / ".gitignore").write_bytes(b"node_modules/\r\n")
        self.installed("--harden")
        raw = (self.target / ".gitignore").read_bytes()
        self.assertNotRegex(raw, rb"(?<!\r)\n")
        self.assertIn(b"goblin-gitignore:begin", raw)

    def test_an_edited_gitignore_block_is_not_replaced(self):
        self.installed("--harden")
        path = self.target / ".gitignore"
        path.write_text(path.read_text(encoding="utf-8").replace("*.pem\n", ""), encoding="utf-8")
        before = tree(self.target)
        code, _, err = self.run_install("--harden", "--update", "--apply")
        self.assertEqual(code, 3)
        self.assertIn("nothing was written", err)
        self.assertEqual(tree(self.target), before)

    def test_a_different_existing_hook_is_a_collision_and_nothing_is_written(self):
        hook = self.target / ".githooks" / "pre-commit"
        hook.parent.mkdir()
        hook.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
        before = tree(self.target)
        code, _, err = self.run_install("--harden", "--apply")
        self.assertEqual(code, 3)
        self.assertIn("nothing was written", err)
        self.assertEqual(tree(self.target), before)

    def test_codex_only_skips_the_claude_settings_but_installs_the_rest(self):
        self.installed("--harden", "--adapter", "codex")
        self.assertFalse((self.target / ".claude").exists())
        self.assertTrue((self.target / ".codex" / "rules" / "goblin.rules").is_file())
        self.assertTrue((self.target / ".goblin" / "bin" / "codex_doctor.py").is_file())
        config = tomllib.loads((self.target / ".codex" / "config.toml").read_text(encoding="utf-8"))
        self.assertEqual(config["default_permissions"], "goblin")
        hooks = json.loads((self.target / ".codex" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        self.assertIn("--host codex --mode warn", hooks["PreToolUse"][0]["hooks"][0]["command"])
        self.assertIn("SubagentStop", hooks)
        code, out, _ = self.run_install("--harden", "--adapter", "codex", "--status")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.target / ".goblin" / "bin" / "secret_scan.py").is_file())
        self.assertTrue((self.target / ".github" / "workflows" / "goblin-gate.yml").is_file())

    def test_the_guard_mode_flag_needs_the_hardening_flag(self):
        code, _, err = self.run_install("--guard-mode", "block")
        self.assertEqual(code, 3)
        self.assertIn("--harden", err)
        self.assertEqual(tree(self.target), {})

    def test_block_mode_is_kept_on_a_later_run_and_can_be_changed_back(self):
        self.installed("--harden", "--guard-mode", "block")
        self.assertIn("--mode block", self.guard_entries()[0]["hooks"][0]["command"])
        self.installed("--harden")
        self.assertIn("--mode block", self.guard_entries()[0]["hooks"][0]["command"])
        self.installed("--harden", "--guard-mode", "warn")
        self.assertIn("--mode warn", self.guard_entries()[0]["hooks"][0]["command"])
        self.assertEqual(len(self.guard_entries()), 1)


class HardenCodexConfig(HardenBase):
    def config(self):
        return self.target / ".codex" / "config.toml"

    def write_config(self, text):
        self.config().parent.mkdir(exist_ok=True)
        self.config().write_text(text, encoding="utf-8")

    def install(self, *extra):
        return self.run_install("--adapter", "codex", "--harden", "--apply", *extra)

    def test_a_projects_own_config_is_kept_and_ours_added_around_it(self):
        mine = 'model_verbosity = "low"\nweb_search = "cached"\n\n[agents]\nenabled = true\n'
        self.write_config(mine)
        code, _, err = self.install()
        self.assertEqual(code, 0, err)
        text = self.config().read_text(encoding="utf-8")
        self.assertIn(mine, text)
        data = tomllib.loads(text)
        self.assertEqual((data["default_permissions"], data["web_search"]), ("goblin", "cached"))
        self.assertEqual(data["permissions"]["goblin"]["extends"], ":workspace")
        self.assertEqual(data["agents"], {"enabled": True})
        code, out, _ = self.run_install("--adapter", "codex", "--harden", "--status")
        self.assertEqual(code, 0, out)

    def test_a_config_that_sets_the_sandbox_is_refused_and_nothing_is_written(self):
        for mine in ('sandbox_mode = "read-only"\n', 'default_permissions = ":workspace"\n', "not toml ["):
            self.write_config(mine)
            before = tree(self.target)
            code, _, _ = self.install()
            self.assertEqual(code, 3, mine)
            self.assertEqual(tree(self.target), before)

    def test_an_edited_goblin_section_is_not_replaced(self):
        self.write_config("[agents]\nenabled = true\n")
        self.install()
        text = self.config().read_text(encoding="utf-8").replace('"~/.aws" = "deny"\n', "")
        self.config().write_text(text, encoding="utf-8")
        code, _, _ = self.install("--update")
        self.assertEqual(code, 3)
        self.assertEqual(self.config().read_text(encoding="utf-8"), text)


class HardenSettings(HardenBase):
    def test_existing_settings_are_kept_and_a_backup_is_written(self):
        other = {"matcher": "Edit", "hooks": [{"type": "command", "command": "echo mine"}]}
        self.write_settings(
            {
                "model": "x",
                "permissions": {"allow": ["Bash(ls:*)"], "deny": ["Read(./secret.txt)", "Bash(rm -rf:*)"]},
                "hooks": {"PreToolUse": [other]},
            }
        )
        original = (self.target / ".claude" / "settings.json").read_bytes()
        self.installed("--harden")
        settings = self.settings()
        self.assertEqual(settings["model"], "x")
        self.assertEqual(settings["permissions"]["allow"], ["Bash(ls:*)"])
        deny = settings["permissions"]["deny"]
        self.assertEqual(deny[:2], ["Read(./secret.txt)", "Bash(rm -rf:*)"])
        self.assertEqual(deny.count("Bash(rm -rf:*)"), 1)
        for rule in inst.DENY_RULES:
            self.assertIn(rule, deny)
        self.assertIn(other, settings["hooks"]["PreToolUse"])
        self.assertEqual(len(self.guard_entries(settings)), 1)
        backups = list((self.target / ".claude").glob("settings.json.bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), original)

    def test_no_backup_for_a_new_settings_file(self):
        self.installed("--harden")
        self.assertEqual(list((self.target / ".claude").glob("settings.json.bak-*")), [])

    def test_an_old_guard_entry_is_moved_to_the_installed_script_not_duplicated(self):
        old = {
            "matcher": "Agent|Task|Bash",
            "hooks": [
                {"type": "command", "command": 'python3 "$CLAUDE_PROJECT_DIR/scripts/goblin_guard.py" --mode warn'}
            ],
        }
        self.write_settings({"hooks": {"PreToolUse": [old]}})
        self.installed("--harden")
        entries = self.guard_entries()
        self.assertEqual(len(entries), 1)
        self.assertNotIn("scripts/goblin_guard.py", entries[0]["hooks"][0]["command"])

    def test_settings_that_are_not_valid_json_are_refused_untouched(self):
        path = self.target / ".claude" / "settings.json"
        path.parent.mkdir()
        path.write_text("{ not json", encoding="utf-8")
        before = tree(self.target)
        code, _, err = self.run_install("--harden", "--apply")
        self.assertEqual(code, 3)
        self.assertIn("valid JSON", err + "".join(self.run_install("--harden")[1]))
        self.assertEqual(tree(self.target), before)

    def test_settings_with_the_wrong_shape_are_refused_untouched(self):
        for bad in ([], {"permissions": []}, {"permissions": {"deny": "x"}}, {"hooks": []}):
            with self.subTest(bad=bad):
                path = self.target / ".claude" / "settings.json"
                path.parent.mkdir(exist_ok=True)
                path.write_text(json.dumps(bad), encoding="utf-8")
                before = tree(self.target)
                code, _, _ = self.run_install("--harden", "--apply")
                self.assertEqual(code, 3)
                self.assertEqual(tree(self.target), before)

    def test_a_symlinked_settings_file_is_refused(self):
        if not hasattr(os, "symlink"):
            self.skipTest("no symlinks")
        real = self.target / "real.json"
        real.write_text("{}", encoding="utf-8")
        (self.target / ".claude").mkdir()
        try:
            (self.target / ".claude" / "settings.json").symlink_to(real)
        except OSError:
            self.skipTest("cannot create symlinks here")
        before = tree(self.target)
        code, _, _ = self.run_install("--harden", "--apply")
        self.assertEqual(code, 3)
        self.assertEqual(tree(self.target), before)
        self.assertEqual(real.read_text(encoding="utf-8"), "{}")


class HardenInstalledScripts(HardenBase):
    """The copies must work from where they were put, with nothing else from this repository."""

    def run_script(self, rel, *args, stdin=None):
        return subprocess.run(
            [sys.executable, "-I", str(self.target / rel), *args],
            input=stdin,
            capture_output=True,
            text=True,
            timeout=60,
            cwd=self.target,
            check=False,
        )

    def test_the_installed_guard_finds_its_models_file_and_warns(self):
        self.installed("--harden")
        event = {
            "tool_name": "Agent",
            "tool_input": {"subagent_type": "builder", "model": "opus", "prompt": "do it"},
            "cwd": str(self.target),
        }
        result = self.run_script(".goblin/bin/goblin_guard.py", "--mode", "warn", stdin=json.dumps(event))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("unapproved-model", result.stdout)
        self.assertIn("no-issue", result.stdout)
        self.assertTrue((self.target / ".goblin-state" / "guard-log.jsonl").is_file())

    def test_the_installed_guard_in_block_mode_denies_a_bad_dispatch(self):
        self.installed("--harden")
        event = {
            "tool_name": "Agent",
            "tool_input": {"subagent_type": "builder", "model": "opus", "prompt": "do it"},
            "cwd": str(self.target),
        }
        result = self.run_script(".goblin/bin/goblin_guard.py", "--mode", "block", stdin=json.dumps(event))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("deny", result.stdout)

    def test_the_installed_secret_scan_dry_run_works_from_the_copy(self):
        self.installed("--harden")
        result = self.run_script(".goblin/bin/secret_scan.py", "--dry-run", "--history")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("sha256=", result.stdout)

    def test_the_installed_pr_link_check_passes_a_linked_body_and_rejects_an_unlinked_one(self):
        self.installed("--harden")
        event = self.target / "event.json"
        for body, code in (("Closes #3", 0), ("no link", 1)):
            event.write_text(json.dumps({"pull_request": {"body": body, "user": {"type": "User"}}}), encoding="utf-8")
            result = self.run_script(".goblin/bin/check_pr_links.py", "--event", str(event))
            self.assertEqual(result.returncode, code, (body, result.stderr))
        self.assertIn("no linked issue", result.stderr)

    def test_the_hook_scripts_reference_only_installed_paths(self):
        self.installed("--harden")
        for rel in (".githooks/pre-commit", ".github/workflows/goblin-gate.yml"):
            text = (self.target / rel).read_text(encoding="utf-8")
            self.assertNotIn("scripts/", text.replace(".goblin/bin/", ""), rel)
            self.assertIn(".goblin/bin/", text, rel)


class HardenLiveScan(HardenBase):
    """The installer's own files must pass the real scanner. Runs only when the pinned gitleaks is already cached
    (or GOBLIN_LIVE_SCAN=1 allows the download), so an offline test run stays offline."""

    def setUp(self):
        super().setUp()
        import secret_scan

        cached = (secret_scan.cache_dir() / ("gitleaks.exe" if sys.platform == "win32" else "gitleaks")).is_file()
        if not (cached or os.environ.get("GOBLIN_LIVE_SCAN") == "1"):
            self.skipTest("pinned gitleaks is not cached; set GOBLIN_LIVE_SCAN=1 to download it")
        self.git_exe = shutil.which("git")
        if self.git_exe is None:
            self.skipTest("git is not available")

    def git(self, *args):
        return subprocess.run(
            [self.git_exe, "-C", str(self.target), "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def scan(self, *args):
        return subprocess.run(
            [sys.executable, "-I", str(self.target / ".goblin" / "bin" / "secret_scan.py"), *args],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=self.target,
            check=False,
        )

    def test_the_installed_files_pass_the_scan_staged_and_in_history(self):
        self.git("init", "-q")
        self.installed("--harden")
        self.git("add", "-A")
        staged = self.scan("--staged")
        self.assertEqual(staged.returncode, 0, staged.stderr)
        self.assertEqual(self.git("commit", "-qm", "install").returncode, 0)
        history = self.scan("--history", "--strict")
        self.assertEqual(history.returncode, 0, history.stderr)

    def test_a_real_looking_secret_is_still_caught_including_inside_the_record(self):
        self.git("init", "-q")
        self.installed("--harden")
        record = self.target / ".goblin" / "install.json"
        data = json.loads(record.read_text(encoding="utf-8"))
        data["files"]["notes.txt"] = "ghp_" + "Ab3dE6gH9jK2mN5pQ8sT1vW4yZ7bC0eF3hJ6"
        record.write_text(json.dumps(data, indent=2), encoding="utf-8")
        (self.target / "leak.txt").write_text('token = "ghp_' + "Zx9wV8uT7sR6qP5oN4mL3kJ2iH1gF0eD9cB8" + '"\n')
        self.git("add", "-A")
        found = self.scan("--staged")
        self.assertEqual(found.returncode, 1)
        self.assertIn("leak.txt", found.stderr)
        self.assertIn(".goblin/install.json", found.stderr)


class HardenGitleaksNote(HardenBase):
    def test_a_project_with_its_own_gitleaks_config_is_told_what_to_add(self):
        (self.target / ".gitleaks.toml").write_text("# mine\n", encoding="utf-8")
        code, out, err = self.run_install("--harden", "--apply")
        self.assertEqual(code, 0, err)
        self.assertIn(".gitleaks.toml", out)
        self.assertIn("BUILTIN_CONFIG", out)
        self.assertEqual((self.target / ".gitleaks.toml").read_text(encoding="utf-8"), "# mine\n")

    def test_a_project_without_one_is_not_told(self):
        code, out, _ = self.run_install("--harden", "--apply")
        self.assertEqual(code, 0)
        self.assertNotIn("BUILTIN_CONFIG", out)


if __name__ == "__main__":
    unittest.main()
