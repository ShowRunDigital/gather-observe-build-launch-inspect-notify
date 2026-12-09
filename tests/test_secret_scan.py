import io
import json
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import secret_scan as ss  # noqa: E402


def tar_with(name, payload=b"bin"):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo(name)
        info.size = len(payload)
        tf.addfile(info, io.BytesIO(payload))
    return buf.getvalue()


class PinTable(unittest.TestCase):
    def test_every_supported_platform_has_a_full_sha256(self):
        self.assertEqual(
            set(ss.PINS),
            {("darwin", "arm64"), ("darwin", "x64"), ("linux", "arm64"), ("linux", "x64"), ("windows", "x64")},
        )
        for asset, digest in ss.PINS.values():
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
            self.assertIn(ss.VERSION, asset)

    def test_machine_names_are_normalised(self):
        self.assertEqual(ss.platform_key("Darwin", "arm64"), ("darwin", "arm64"))
        self.assertEqual(ss.platform_key("Linux", "x86_64"), ("linux", "x64"))
        self.assertEqual(ss.platform_key("Windows", "AMD64"), ("windows", "x64"))

    def test_an_unpinned_platform_is_refused(self):
        with self.assertRaises(ss.ScanError):
            ss.pin_for("freebsd", "x86_64")


class Verification(unittest.TestCase):
    def test_a_matching_archive_passes_and_a_changed_one_is_refused(self):
        data = tar_with("gitleaks")
        self.assertEqual(ss.verified_archive(data, ss.sha256_hex(data)), data)
        with self.assertRaises(ss.ScanError):
            ss.verified_archive(data + b"x", ss.sha256_hex(data))

    def test_extract_reads_only_the_gitleaks_member(self):
        self.assertEqual(ss.extract_binary(tar_with("gitleaks", b"ok"), "x.tar.gz"), b"ok")
        with self.assertRaises(ss.ScanError):
            ss.extract_binary(tar_with("../gitleaks", b"evil"), "x.tar.gz")
        with self.assertRaises(ss.ScanError):
            ss.extract_binary(tar_with("other", b"x"), "x.tar.gz")

    def test_extract_from_a_zip(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("gitleaks.exe", b"win")
        self.assertEqual(ss.extract_binary(buf.getvalue(), "x.zip"), b"win")

    def test_a_non_https_download_is_refused(self):
        with self.assertRaises(ss.ScanError):
            ss.download("http://example.invalid/x")

    def test_a_download_that_fails_the_pin_is_never_written_or_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "c"
            with (
                mock.patch.object(ss, "download", return_value=tar_with("gitleaks")),
                self.assertRaises(ss.ScanError),
            ):
                ss.ensure_binary(cache, "linux", "x86_64")
            self.assertFalse((cache / "gitleaks").exists())


class Findings(unittest.TestCase):
    def test_the_summary_has_rule_file_and_line_but_never_the_secret(self):
        report = json.dumps(
            [
                {
                    "RuleID": "aws-access-token",
                    "File": "a/b.py",
                    "StartLine": 7,
                    "Secret": "TOPSECRET",
                    "Match": "TOPSECRET",
                }
            ]
        )
        out = ss.findings_summary(report)
        self.assertEqual(out, ["aws-access-token a/b.py:7"])
        self.assertNotIn("TOPSECRET", "".join(out))

    def test_empty_and_bad_reports(self):
        self.assertEqual(ss.findings_summary(""), [])
        self.assertEqual(ss.findings_summary("[]"), [])
        with self.assertRaises(ss.ScanError):
            ss.findings_summary("{not json")
        with self.assertRaises(ss.ScanError):
            ss.findings_summary('{"a": 1}')


class Argv(unittest.TestCase):
    def test_staged_mode_scans_only_staged_and_redacts(self):
        argv = ss.build_argv(Path("gl"), "staged", Path("r.json"), None)
        self.assertIn("--staged", argv)
        self.assertIn("--redact", argv)
        self.assertNotIn("--config", argv)

    def test_history_mode_has_no_staged_flag_and_passes_a_config(self):
        argv = ss.build_argv(Path("gl"), "history", Path("r.json"), Path("c.toml"))
        self.assertNotIn("--staged", argv)
        self.assertEqual(argv[argv.index("--config") + 1], "c.toml")


class Offline(unittest.TestCase):
    def run_scan(self, mode, strict):
        with (
            mock.patch.object(ss, "repo_root", return_value=REPO),
            mock.patch.object(
                ss, "ensure_binary", side_effect=ss.OfflineError("could not download gitleaks: URLError")
            ),
        ):
            return ss.scan(mode, strict)

    def test_the_hook_does_not_block_work_when_offline(self):
        self.assertEqual(self.run_scan("staged", False), 0)

    def test_ci_and_strict_runs_fail_when_the_scan_cannot_run(self):
        self.assertEqual(self.run_scan("history", False), 1)
        self.assertEqual(self.run_scan("staged", True), 1)


class Cli(unittest.TestCase):
    def test_dry_run_downloads_and_runs_nothing(self):
        # platform.system() shells out on some Windows/Python combinations, so the platform lookup is fixed first.
        with (
            mock.patch.object(ss, "platform_key", return_value=("linux", "x64")),
            mock.patch.object(ss, "download") as dl,
            mock.patch.object(ss.subprocess, "run") as run,
        ):
            self.assertEqual(ss.main(["--staged", "--dry-run"]), 0)
        dl.assert_not_called()
        run.assert_not_called()

    def test_a_mode_is_required(self):
        with self.assertRaises(SystemExit) as cm:
            ss.main([])
        self.assertEqual(cm.exception.code, 2)

    def test_the_cache_honours_the_override(self):
        self.assertEqual(ss.cache_dir({"GOBLIN_CACHE_DIR": "/path/to/c"}), Path("/path/to/c") / "gitleaks" / ss.VERSION)


if __name__ == "__main__":
    unittest.main()
