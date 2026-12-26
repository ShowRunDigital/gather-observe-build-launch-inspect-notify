import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


guard = load("goblin_guard")
hooks = load("install_hooks")


def spawn(cwd, **tool_input):
    # The message is encrypted on Codex; the guard must not depend on it.
    return {
        "hook_event_name": "PreToolUse",
        "tool_name": "collaborationspawn_agent",
        "cwd": str(cwd),
        "tool_input": {"task_name": "t", "message": "gAAAAA-opaque", **tool_input},
    }


def rules(event, host="codex"):
    return [rule for rule, _ in guard.evaluate(event, REPO, host)]


class CodexDispatch(unittest.TestCase):
    def test_a_role_agent_with_a_pinned_model_is_clean(self):
        self.assertEqual(rules(spawn(REPO, agent_type="builder")), [])

    def test_the_project_is_found_from_a_subdirectory(self):
        self.assertEqual(rules(spawn(REPO / "docs", agent_type="builder")), [])

    def test_no_role_and_no_model_is_flagged(self):
        self.assertEqual(rules(spawn(REPO)), ["no-model"])

    def test_a_gated_model_is_flagged_and_an_approved_one_is_not(self):
        self.assertEqual(rules(spawn(REPO, agent_type="worker", model="gpt-6.3-astra")), ["unapproved-model"])
        self.assertEqual(rules(spawn(REPO, agent_type="worker", model="gpt-6-luna")), [])

    def test_the_agent_file_model_wins_over_the_spawn_value(self):
        self.assertEqual(rules(spawn(REPO, agent_type="builder", model="gpt-6.3-astra")), [])


class CodexReportsAndWaits(unittest.TestCase):
    def stop(self, text, agent_type="builder"):
        return {"hook_event_name": "SubagentStop", "agent_type": agent_type, "last_assistant_message": text}

    def test_report_issue_line(self):
        self.assertEqual(rules(self.stop("STATUS: done\nISSUE: example/repo#7\n")), [])
        self.assertEqual(rules(self.stop("ISSUE: missing from brief\n")), ["report-no-issue"])
        self.assertEqual(rules(self.stop("ISSUE: example/repo#0\n")), ["report-no-issue"])
        self.assertEqual(rules(self.stop("hello", agent_type="worker")), [])

    def test_a_report_finding_never_denies(self):
        out = guard.render([("report-no-issue", "x")], "block", "SubagentStop")
        self.assertEqual(set(json.loads(out)), {"systemMessage"})

    def test_only_the_lead_is_flagged_for_waiting_and_the_advice_is_for_codex(self):
        event = {"tool_name": "Bash", "tool_input": {"command": "sleep 30"}}
        found = guard.evaluate(event, REPO, "codex")
        self.assertEqual([r for r, _ in found], ["lead-wait"])
        self.assertNotIn("run_in_background", found[0][1])
        self.assertEqual(rules({**event, "agent_id": "a1"}), [])


class CodexHooksFile(unittest.TestCase):
    def test_install_is_idempotent_keeps_other_hooks_and_uninstalls_cleanly(self):
        mine = {"hooks": {"SubagentStop": [{"hooks": [{"type": "command", "command": "echo mine"}]}]}}
        once = hooks.apply_change(mine, "warn", host="codex")
        self.assertEqual(hooks.apply_change(once, "warn", host="codex"), once)
        self.assertEqual(len(once["hooks"]["SubagentStop"]), 2)
        self.assertEqual(once["hooks"]["PreToolUse"][0]["matcher"], "Bash|.*spawn_agent")
        self.assertEqual(hooks.apply_change(once, "warn", uninstall=True, host="codex"), mine)

    @unittest.skipIf(sys.platform == "win32", "POSIX command; Windows uses commandWindows")
    def test_the_command_never_exits_2_when_the_guard_is_missing(self):
        # Codex reads exit 2 as a deny, and Python exits 2 when it cannot open a script.
        command, _ = hooks.codex_commands("block", "no/such/goblin_guard.py")
        with tempfile.TemporaryDirectory() as tmp:
            done = subprocess.run(
                [shutil.which("sh"), "-c", command], cwd=tmp, input="{}", capture_output=True, text=True
            )
        self.assertEqual(done.returncode, 0)

    def test_the_windows_command_runs_the_guard_and_tolerates_its_absence(self):
        for script, expect in (("scripts/goblin_guard.py", "lead-wait"), ("no/such/goblin_guard.py", "")):
            _, command = hooks.codex_commands("block", script)
            code = command.removeprefix('python -c "').removesuffix('"')
            event = json.dumps({"tool_name": "Bash", "agent_id": "", "tool_input": {"command": "sleep 30"}})
            with tempfile.TemporaryDirectory() as tmp:
                if expect:
                    target = Path(tmp) / script
                    target.parent.mkdir(parents=True)
                    target.write_bytes((REPO / script).read_bytes())
                done = subprocess.run(
                    [sys.executable, "-c", code], cwd=tmp, input=event, capture_output=True, text=True
                )
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn(expect, done.stdout)


if __name__ == "__main__":
    unittest.main()
