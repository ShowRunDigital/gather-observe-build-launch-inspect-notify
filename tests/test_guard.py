import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import goblin_guard as guard  # noqa: E402

GOOD_BRIEF = "role: builder\nmodel: claude-sonnet-5-5\nissue: acme/tools#12\n\nDo the thing.\n"


def dispatch(prompt, **extra):
    tool_input = {"subagent_type": "general-purpose", "prompt": prompt}
    tool_input.update(extra)
    return {"tool_name": "Agent", "tool_input": tool_input, "cwd": str(REPO)}


def bash(command, **extra):
    event = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(REPO)}
    event.update(extra)
    return event


def rules(event):
    return [r for r, _ in guard.evaluate(event, REPO)]


class TestDispatchRules(unittest.TestCase):
    def test_a_complete_brief_is_clean(self):
        self.assertEqual(rules(dispatch(GOOD_BRIEF)), [])

    def test_a_role_agent_that_pins_a_model_needs_no_model_line(self):
        event = dispatch("issue: acme/tools#12\nwork", subagent_type="builder")
        self.assertEqual(rules(event), [])  # reads model: claude-sonnet-5-5 from .claude/agents/builder.md

    def test_no_model_is_flagged(self):
        self.assertEqual(rules(dispatch("issue: acme/tools#12\nwork")), ["no-model"])

    def test_inherit_is_flagged_as_a_line_and_as_a_parameter(self):
        self.assertEqual(rules(dispatch("model: inherit\nissue: acme/tools#12")), ["inherit-model"])
        self.assertEqual(rules(dispatch("issue: acme/tools#12", model="inherit")), ["inherit-model"])

    def test_gated_or_unknown_models_are_flagged(self):
        for model in ("opus", "fable", "claude-opus-9", "gpt-whatever"):
            self.assertEqual(rules(dispatch(f"model: {model}\nissue: acme/tools#12")), ["unapproved-model"], model)

    def test_aliases_and_pinned_ids_pass(self):
        for model in ("sonnet", "haiku", "claude-sonnet-5-5", "claude-haiku-5-5"):
            self.assertEqual(rules(dispatch(f"model: {model}\nissue: acme/tools#12")), [], model)

    def test_a_todo_placeholder_in_models_json_never_counts_as_a_model(self):
        self.assertNotIn("TODO-set-an-exact-openai-model-id", guard.allowed_models(REPO))

    def test_missing_or_malformed_issue_is_flagged(self):
        self.assertEqual(rules(dispatch("model: sonnet\nwork")), ["no-issue"])
        found = guard.evaluate(dispatch("model: sonnet\nissue: 12"), REPO)
        self.assertEqual([r for r, _ in found], ["no-issue"])
        self.assertIn("not in the form", found[0][1])

    def test_the_template_placeholder_issue_is_flagged(self):
        for line in ("issue: owner/repo#0", "issue: owner/repo#7", "issue: acme/tools#0"):
            self.assertEqual(rules(dispatch(f"model: sonnet\n{line}")), ["issue-placeholder"], line)

    def test_an_issue_mentioned_inside_prose_does_not_count(self):
        self.assertEqual(rules(dispatch("model: sonnet\nsee issue: acme/tools#12 for background")), ["no-issue"])

    def test_non_dispatch_tools_are_ignored(self):
        self.assertEqual(rules({"tool_name": "Read", "tool_input": {"file_path": "x"}}), [])


class TestLeadWaitRule(unittest.TestCase):
    def test_waits_are_flagged(self):
        for cmd in (
            "gh run watch 123",
            "gh pr checks 5 --watch",
            "gh pr checks 5 -w",
            "sleep 30",
            "cd x && sleep 2m",
            "while true; do gh pr view 5; sleep 1; done",
            "until [ -f done ]; do sleep 1; done",
            "Start-Sleep -Seconds 60",
            "sleep $DELAY",
        ):
            self.assertEqual(rules(bash(cmd)), ["lead-wait"], cmd)

    def test_ordinary_commands_and_short_sleeps_pass(self):
        for cmd in ("ls -la", "sleep 2", "Start-Sleep 1", "gh pr checks 5", "gh run list", "git status"):
            self.assertEqual(rules(bash(cmd)), [], cmd)

    def test_words_that_are_only_arguments_are_data(self):
        for cmd in ('echo "gh run watch"', 'git commit -m "sleep 30 then watch"', "grep sleep notes.txt"):
            self.assertEqual(rules(bash(cmd)), [], cmd)

    def test_background_runs_and_subagents_are_allowed_to_wait(self):
        event = bash("gh run watch 123")
        event["tool_input"]["run_in_background"] = True
        self.assertEqual(rules(event), [])
        self.assertEqual(rules(bash("gh run watch 123", agent_id="abc123")), [])

    def test_the_exemption_needs_a_real_reason(self):
        self.assertEqual(rules(bash("sleep 30  # lead-wait: ok - waiting on the vendor's rate limit reset")), [])
        self.assertEqual(rules(bash("sleep 30  # lead-wait: ok - x")), ["lead-wait"])


class TestOutput(unittest.TestCase):
    def test_clean_call_prints_nothing(self):
        self.assertEqual(guard.render([], "warn"), "")

    def test_warn_allows_and_explains(self):
        out = json.loads(guard.render([("no-issue", "msg")], "warn"))
        self.assertIn("warn mode: allowed", out["systemMessage"])
        self.assertIn("additionalContext", out["hookSpecificOutput"])
        self.assertNotIn("permissionDecision", out["hookSpecificOutput"])

    def test_block_denies_with_the_reason(self):
        out = json.loads(guard.render([("no-issue", "msg")], "block"))
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("[no-issue]", out["hookSpecificOutput"]["permissionDecisionReason"])


class TestMain(unittest.TestCase):
    def run_main(self, raw, *argv):
        out = io.StringIO()
        code = guard.main(list(argv), stdin=io.StringIO(raw), stdout=out)
        return code, out.getvalue()

    def test_garbage_input_fails_open_with_a_visible_warning(self):
        for raw in ("", "not json", "[1, 2]"):
            code, out = self.run_main(raw, "--mode", "block")
            self.assertEqual(code, 0, raw)
            self.assertIn("allowed without a check", json.loads(out)["systemMessage"], raw)

    def test_unknown_command_line_words_never_break_the_hook(self):
        code, _ = self.run_main(json.dumps({"tool_name": "Read"}), "--bogus", "--mode", "warn")
        self.assertEqual(code, 0)

    def test_log_holds_counts_only_never_prompt_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            canary = "CANARY-VALUE-123"
            event = dispatch(f"text {canary}", subagent_type="general-purpose")
            event["cwd"] = tmp
            self.run_main(json.dumps(event))
            log = (Path(tmp) / guard.LOG_NAME).read_text(encoding="utf-8")
            self.assertNotIn(canary, log)
            rec = json.loads(log.splitlines()[0])
            self.assertEqual(sorted(rec["rules"]), ["no-issue", "no-model"])
            self.assertEqual(rec["decision"], "warn")
            self.assertIn("warn=1", guard.summary(tmp))

    def test_summary_with_no_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(guard.summary(tmp), "no decisions logged yet")


class TestRealProcess(unittest.TestCase):
    def run_script(self, event, mode):
        script = REPO / "scripts" / "goblin_guard.py"
        return subprocess.run(
            [sys.executable, str(script), "--mode", mode],
            input=json.dumps(event),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def test_block_mode_denies_a_bad_dispatch_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            event = dispatch("no model and no issue")
            event["cwd"] = tmp
            proc = self.run_script(event, "block")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_warn_mode_allows_the_same_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            event = dispatch("no model and no issue")
            event["cwd"] = tmp
            proc = self.run_script(event, "warn")
        self.assertNotIn("permissionDecision", proc.stdout)
        self.assertIn("warn mode: allowed", proc.stdout)


if __name__ == "__main__":
    unittest.main()
