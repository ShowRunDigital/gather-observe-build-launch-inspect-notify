import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import install_hooks as ih  # noqa: E402

OTHER_HOOK = {"matcher": "Write", "hooks": [{"type": "command", "command": "echo keep-me"}]}


class InstallCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / ".claude" / "settings.json"

    def run_main(self, *argv):
        out = io.StringIO()
        code = ih.main(["--settings", str(self.path), *argv], out=out)
        return code, out.getvalue()

    def read(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def backups(self):
        return sorted(self.path.parent.glob("settings.json.bak-*"))


class TestInstall(InstallCase):
    def test_preview_writes_nothing(self):
        code, out = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("nothing written", out)
        self.assertFalse(self.path.exists())

    def test_apply_creates_the_file_with_one_entry(self):
        self.assertEqual(self.run_main("--apply")[0], 0)
        pre = self.read()["hooks"]["PreToolUse"]
        self.assertEqual(len(pre), 1)
        self.assertEqual(pre[0]["matcher"], "Agent|Task|Bash")
        command = pre[0]["hooks"][0]["command"]
        self.assertIn("python3", command)
        self.assertIn("|| python ", command)  # fallback for machines with no python3
        self.assertIn("--mode warn", command)

    def test_second_apply_is_a_no_op_with_no_new_backup(self):
        self.run_main("--apply")
        before = self.path.read_bytes()
        code, out = self.run_main("--apply")
        self.assertEqual(code, 0)
        self.assertIn("already up to date", out)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.backups(), [])

    def test_other_hooks_and_settings_survive_and_a_backup_is_kept(self):
        self.path.parent.mkdir(parents=True)
        original = {"permissions": {"allow": ["Bash(ls)"]}, "hooks": {"PreToolUse": [OTHER_HOOK], "Stop": [{"x": 1}]}}
        self.path.write_text(json.dumps(original), encoding="utf-8")
        self.run_main("--apply")
        data = self.read()
        self.assertEqual(data["permissions"], original["permissions"])
        self.assertEqual(data["hooks"]["Stop"], [{"x": 1}])
        self.assertEqual(data["hooks"]["PreToolUse"][0], OTHER_HOOK)
        self.assertEqual(len(data["hooks"]["PreToolUse"]), 2)
        self.assertEqual(len(self.backups()), 1)
        self.assertEqual(json.loads(self.backups()[0].read_text(encoding="utf-8")), original)

    def test_changing_mode_updates_in_place_without_a_duplicate(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps({"hooks": {"PreToolUse": [OTHER_HOOK]}}), encoding="utf-8")
        self.run_main("--apply")
        self.run_main("--mode", "block", "--apply")
        pre = self.read()["hooks"]["PreToolUse"]
        self.assertEqual(len(pre), 2)
        self.assertIn("--mode block", pre[1]["hooks"][0]["command"])
        self.assertNotIn("--mode warn", json.dumps(pre))

    def test_status_reports_mode(self):
        self.assertIn("not installed", self.run_main("--status")[1])
        self.run_main("--mode", "block", "--apply")
        self.assertIn("mode block", self.run_main("--status")[1])


class TestUninstall(InstallCase):
    def test_uninstall_removes_only_ours_and_tidies_empty_keys(self):
        self.run_main("--apply")
        self.run_main("--uninstall", "--apply")
        self.assertEqual(self.read(), {})

    def test_uninstall_keeps_foreign_hooks(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps({"hooks": {"PreToolUse": [OTHER_HOOK]}}), encoding="utf-8")
        self.run_main("--apply")
        self.run_main("--uninstall", "--apply")
        self.assertEqual(self.read(), {"hooks": {"PreToolUse": [OTHER_HOOK]}})


class TestRefusals(InstallCase):
    def test_invalid_json_is_never_overwritten(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{ not json", encoding="utf-8")
        code, _ = self.run_main("--apply")
        self.assertEqual(code, 1)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{ not json")
        self.assertEqual(self.backups(), [])

    def test_wrong_shapes_are_refused_unchanged(self):
        for bad in ({"hooks": []}, {"hooks": {"PreToolUse": {}}}, [1]):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(bad), encoding="utf-8")
            before = self.path.read_bytes()
            self.assertEqual(self.run_main("--apply")[0], 1, bad)
            self.assertEqual(self.path.read_bytes(), before, bad)

    def test_a_file_that_changes_while_installing_is_not_overwritten(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{}", encoding="utf-8")
        real = ih.os.replace

        def racing_replace(src, dst):  # pragma: no cover - never reached when the guard works
            raise AssertionError("replaced a file that changed underneath the install")

        original_read = Path.read_bytes
        calls = {"n": 0}

        def read_bytes_then_change(p):
            data = original_read(p)
            if p == self.path:
                calls["n"] += 1
                if calls["n"] == 1:  # the first read is the 'before' snapshot; change the file right after it
                    p.write_text('{"changed": true}', encoding="utf-8")
            return data

        Path.read_bytes = read_bytes_then_change
        ih.os.replace = racing_replace
        try:
            with self.assertRaisesRegex(ih.InstallError, "changed while installing"):
                ih.write_atomic(self.path, {"hooks": {}})
        finally:
            Path.read_bytes = original_read
            ih.os.replace = real
        self.assertEqual(self.read(), {"changed": True})


if __name__ == "__main__":
    unittest.main()
