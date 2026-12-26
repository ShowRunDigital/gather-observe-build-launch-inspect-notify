import importlib.util
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("codex_doctor", REPO / "scripts" / "codex_doctor.py")
doctor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(doctor)

MODELS = {"gpt-6.2-sol", "gpt-6-luna"}
CONFIG = {"default_permissions": "goblin", "sandbox_mode": None}


install_spec = importlib.util.spec_from_file_location("install_hooks", REPO / "scripts" / "install_hooks.py")
install_hooks = importlib.util.module_from_spec(install_spec)
install_spec.loader.exec_module(install_hooks)


def hook(event, trust="trusted", enabled=True, command=None, matcher=None):
    return {
        "eventName": event,
        "command": command or install_hooks.codex_commands("warn", ".goblin/bin/goblin_guard.py")[0],
        "matcher": doctor.MATCHERS[event] if matcher is None else matcher,
        "trustStatus": trust,
        "enabled": enabled,
    }


def good_hooks():
    return [hook("preToolUse"), hook("permissionRequest"), hook("subagentStop")]


class Doctor(unittest.TestCase):
    def run_doctor(self, hooks, models=MODELS, extra=(), config=CONFIG, leaks=()):
        launched, out = [], io.StringIO()
        with mock.patch.object(doctor.shutil, "which", return_value="codex"):
            code = doctor.main(
                ["--project", str(REPO), *extra],
                out=out,
                ask=lambda codex, project: (hooks, models, config),
                probe=lambda codex, project: list(leaks),
                run=lambda command: launched.append(command) or 0,
            )
        return code, out.getvalue(), launched

    def test_this_repository_passes_with_trusted_hooks(self):
        code, out, _ = self.run_doctor(good_hooks())
        self.assertEqual(code, 0, out)

    def test_every_way_a_hook_can_be_off_fails(self):
        for hooks in (
            [],
            [hook("preToolUse")],
            [hook("preToolUse", "untrusted"), *good_hooks()[1:]],
            [hook("preToolUse", "modified"), *good_hooks()[1:]],
            [hook("preToolUse", enabled=False), *good_hooks()[1:]],
        ):
            code, out, _ = self.run_doctor(hooks)
            self.assertEqual(code, 1, out)

    def test_a_hook_that_is_not_as_installed_fails(self):
        for bad in (
            hook("preToolUse", command="true # scripts/goblin_guard.py"),
            hook("preToolUse", matcher="nothing"),
            hook("preToolUse", command="python3 scripts/goblin_guard.py"),
        ):
            code, out, _ = self.run_doctor([bad, *good_hooks()[1:]])
            self.assertEqual(code, 1, out)
            self.assertIn("not as installed", out)

    def test_both_installed_command_forms_are_recognised(self):
        for mode in ("warn", "block"):
            for script in ("scripts/goblin_guard.py", ".goblin/bin/goblin_guard.py"):
                posix, windows = install_hooks.codex_commands(mode, script)
                self.assertTrue(doctor.COMMAND_RE.fullmatch(posix), posix)
                self.assertTrue(doctor.WINDOWS_RE.fullmatch(windows), windows)

    def test_the_expected_matchers_are_the_installed_ones(self):
        installed = install_hooks.apply_change({}, "block", host="codex")["hooks"]
        found = {name[0].lower() + name[1:]: entries[0]["matcher"] for name, entries in installed.items()}
        self.assertEqual(found, doctor.MATCHERS)

    def test_a_missing_model_fails(self):
        code, out, _ = self.run_doctor(good_hooks(), models={"gpt-6-luna"})
        self.assertEqual(code, 1)
        self.assertIn("gpt-6.2-sol", out)

    def test_launch_starts_codex_only_when_everything_passes(self):
        _, _, launched = self.run_doctor(good_hooks(), extra=("--launch", "-m", "x", "say hello"))
        self.assertEqual(launched, [["codex", "--cd", str(REPO), "-m", "x", "say hello"]])
        _, _, launched = self.run_doctor(good_hooks(), extra=("--launch", "resume", "--last"))
        self.assertEqual(len(launched), 1)
        code, _, launched = self.run_doctor([], extra=("--launch",))
        self.assertEqual((code, launched), (1, []))

    def test_launch_refuses_anything_that_could_switch_a_guardrail_off(self):
        for extra in (
            ["-s", "read-only"],
            ["--sandbox=danger-full-access"],
            ["--dangerously-bypass-approvals-and-sandbox"],
            ["--dangerously-bypass-hook-trust"],
            ["-c", "sandbox_mode=x"],
            ["-p", "other"],
            ["--approve-for-me"],
            ["sandbox"],
            ["exec-server"],
            ["logout"],
            ["delete", "x"],
            ["update"],
            ["remote-control", "start"],
        ):
            code, _, launched = self.run_doctor(good_hooks(), extra=("--launch", *extra))
            self.assertEqual((code, launched), (2, []), extra)

    def test_a_replaced_profile_or_a_readable_secret_fails(self):
        for config in ({}, {**CONFIG, "sandbox_mode": "workspace-write"}, {**CONFIG, "default_permissions": "x"}):
            self.assertEqual(self.run_doctor(good_hooks(), config=config)[0], 1, config)
        self.assertEqual(self.run_doctor(good_hooks(), leaks=["readable"])[0], 1)

    def test_the_canary_needs_the_control_read_and_cleans_up(self):
        def sandbox(deny):
            def run(command, **kwargs):
                path = Path(command[-1])
                return mock.Mock(stdout="" if deny(path.name) else path.read_text(encoding="utf-8"))

            return run

        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            self.assertEqual(doctor.canary("codex", project, sandbox(lambda n: n.startswith(".env"))), [])
            self.assertIn("can read", doctor.canary("codex", project, sandbox(lambda n: False))[0])
            self.assertIn("could not run", doctor.canary("codex", project, sandbox(lambda n: True))[0])
            self.assertEqual(list((project / ".goblin-state").iterdir()), [])

    @unittest.skipIf(sys.platform == "win32", "uses a shebang script as a fake codex")
    def test_query_talks_the_protocol_and_reports_a_silent_server(self):
        answers = (
            '{"id":2,"result":{"data":[{"hooks":[{"eventName":"preToolUse"}]}]}}',
            '{"id":3,"result":{"data":[{"model":"m1"}]}}',
            '{"id":4,"result":{"config":{"sandbox_mode":null}}}',
        )
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "codex"
            body = "import sys\n" + "".join(f"print({a!r}, flush=True)\n" for a in answers) + "sys.stdin.read()\n"
            fake.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
            os.chmod(fake, 0o700)
            got = doctor.query(str(fake), tmp, timeout=20)
            self.assertEqual(got, ([{"eventName": "preToolUse"}], {"m1"}, {"sandbox_mode": None}))
            fake.write_text(f"#!{sys.executable}\nimport sys\nsys.stdin.read()\n", encoding="utf-8")
            with self.assertRaises(doctor.CannotAsk):
                doctor.query(str(fake), tmp, timeout=1)


if __name__ == "__main__":
    unittest.main()
