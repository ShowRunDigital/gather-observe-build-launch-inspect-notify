import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import check_pr_links as links  # noqa: E402

USES_RE = re.compile(r"^\s*-?\s*uses:\s*(?P<ref>\S+)\s*(?P<comment>#.*)?$", re.M)
PINNED_RE = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")


def pr(body, user_type="User"):
    return {"pull_request": {"body": body, "user": {"type": user_type}}}


def run_blocks(text):
    """The shell text of every `run:` step: the inline value plus any more-indented lines that follow it."""
    lines, blocks = text.split("\n"), []
    for i, line in enumerate(lines):
        m = re.match(r"^(\s*)(?:-\s+)?run:\s*(.*)$", line)
        if not m:
            continue
        indent = len(m.group(1)) + (2 if line.lstrip().startswith("-") else 0)
        body = [m.group(2)]
        for nxt in lines[i + 1 :]:
            if nxt.strip() and len(nxt) - len(nxt.lstrip()) <= indent:
                break
            body.append(nxt)
        blocks.append("\n".join(body).strip())
    return blocks


def job_block(text, name):
    """The text of one job under `jobs:` (its header line plus every line indented more than the header)."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if re.match(rf"^  {re.escape(name)}:\s*$", line):
            body = [line]
            for nxt in lines[i + 1 :]:
                if nxt.strip() and len(nxt) - len(nxt.lstrip()) <= 2:
                    break
                body.append(nxt)
            return "\n".join(body)
    raise AssertionError(f"job {name!r} not found")


def script_of(block):
    """The shell text of the first `run:` step in a job block, without the YAML block-scalar marker."""
    text = run_blocks(block)[0]
    return re.sub(r"^[|>][+-]?\n?", "", text)


def unpinned_uses(text):
    """The `uses:` references in a workflow that are not a full commit SHA with a version comment."""
    bad = []
    for m in USES_RE.finditer(text):
        ref, comment = m.group("ref"), m.group("comment") or ""
        if ref.startswith("./"):
            continue
        if not PINNED_RE.match(ref) or not re.match(r"#\s*v\d", comment):
            bad.append(ref)
    return bad


WANTED_OS = {"ubuntu-latest", "windows-latest"}
WANTED_PYTHON = {"3.11", "3.13"}
WANTED_EXCLUDES = []
WANTED_EFFECTIVE = {
    ("ubuntu-latest", "3.11"),
    ("ubuntu-latest", "3.13"),
    ("windows-latest", "3.11"),
    ("windows-latest", "3.13"),
}


def _flow_list(block, key):
    m = re.search(rf"(?m)^        {key}: \[([^\]]*)\]\s*$", block)
    if not m:
        return None
    return [v.strip().strip("\"'") for v in m.group(1).split(",") if v.strip()]


def matrix_problems(text):
    """What is wrong with the `test` job matrix: the lists, the exclude entries and the effective combinations."""
    block = job_block(text, "test")
    problems = []
    oses, pythons = _flow_list(block, "os"), _flow_list(block, "python")
    if oses is None or pythons is None:
        return ["the os or python list is missing"]
    if set(oses) != WANTED_OS:
        problems.append(f"os list is {sorted(oses)}")
    if set(pythons) != WANTED_PYTHON:
        problems.append(f"python list is {sorted(pythons)}")
    section = re.search(r"(?m)^        exclude:\s*\n((?:^          .*\n?)*)", block)
    body = section.group(1) if section else ""
    excludes = re.findall(r"(?m)^          - os: (\S+)\n            python: [\"']?([\d.]+)[\"']?\s*$", body)
    if len(excludes) != body.count("- "):
        problems.append("an exclude entry is not in the expected `- os:` / `python:` form")
    if excludes != WANTED_EXCLUDES:
        problems.append(f"exclude list is {excludes}")
    effective = {(o, p) for o in oses for p in pythons} - set(excludes)
    if effective != WANTED_EFFECTIVE:
        problems.append(f"effective matrix is {sorted(effective)}")
    return problems


class TestPrLinkCheck(unittest.TestCase):
    def test_links_are_accepted(self):
        for body in ("Closes #12", "refs #3", "Fixes #7 and more", "Resolves acme/tools#9", "text\n\nRefs #4\n"):
            self.assertTrue(links.check(pr(body))[0], body)

    def test_missing_or_fake_links_fail(self):
        for body in ("", None, "no link here", "Refs #", "Closes #0", "see #12", "prefixes #12", "<!-- Refs #12 -->"):
            self.assertFalse(links.check(pr(body))[0], repr(body))

    def test_the_unfilled_template_fails(self):
        template = (REPO / ".github" / "pull_request_template.md").read_text(encoding="utf-8")
        self.assertFalse(links.check(pr(template))[0])

    def test_bots_and_non_pull_request_events_are_exempt(self):
        self.assertTrue(links.check(pr("bump", user_type="Bot"))[0])
        self.assertTrue(links.check({"ref": "refs/heads/main"})[0])

    def test_main_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            good, bad = Path(tmp) / "good.json", Path(tmp) / "bad.json"
            good.write_text(json.dumps(pr("Closes #1")), encoding="utf-8")
            bad.write_text(json.dumps(pr("nothing")), encoding="utf-8")
            self.assertEqual(links.main(["--event", str(good)]), 0)
            self.assertEqual(links.main(["--event", str(bad)]), 1)
            self.assertEqual(links.main(["--event", str(Path(tmp) / "missing.json")]), 2)

    def test_a_huge_digit_run_is_a_clean_result(self):
        for body in ("Closes #1" + "7" * 5000, "Closes #" + "0" * 5000):
            result = links.check(pr(body))
            self.assertIsInstance(result[0], bool)
        self.assertTrue(links.check(pr("Closes #1" + "7" * 5000))[0])
        self.assertFalse(links.check(pr("Closes #" + "0" * 5000))[0])
        with tempfile.TemporaryDirectory() as tmp:
            ev = Path(tmp) / "huge.json"
            ev.write_text(json.dumps(pr("Closes #1" + "7" * 5000)), encoding="utf-8")
            self.assertEqual(links.main(["--event", str(ev)]), 0)

    def test_links_in_code_fences_and_unterminated_comments_do_not_count(self):
        for body in (
            "```\nCloses #12\n```",
            "~~~\nCloses #12\n~~~",
            "```\nCloses #12",  # unterminated fence runs to the end
            "text <!-- Closes #12",  # unterminated comment runs to the end
            "<!-- hint --> <!-- Closes #12",
        ):
            self.assertFalse(links.check(pr(body))[0], repr(body))

    def test_a_link_outside_fences_and_comments_still_counts(self):
        for body in ("```\ncode\n```\nCloses #12", "<!-- hint -->\nCloses #12", "~~~\nx\n~~~\n\nRefs #3"):
            self.assertTrue(links.check(pr(body))[0], repr(body))
        self.assertTrue(links.check(pr("Closes #12"))[0])

    def test_crlf_and_cr_line_endings_behave_like_lf(self):
        accepted = (
            "Closes #12",
            "```\r\nx\r\n```\r\nCloses #12",
            "<!-- Closes #11 -->\r\nCloses #12",
            "```\rx\r```\rCloses #12",
        )
        rejected = (
            "```\r\nCloses #12\r\n```",
            "```\r\nCloses #12",
            "<!-- Closes #11 -->\r\nno link",
        )
        for body in accepted:
            self.assertTrue(links.check(pr(body))[0], repr(body))
        for body in rejected:
            self.assertFalse(links.check(pr(body))[0], repr(body))

    def test_the_docstring_states_this_is_a_hygiene_check(self):
        self.assertIn("hygiene", links.__doc__)
        self.assertIn("not a security control", links.__doc__)

    def test_non_ascii_digits_do_not_count(self):
        for body in ("Closes #\u0661\u0662", "Closes #1\u0662", "Closes #\uff11"):
            self.assertFalse(links.check(pr(body))[0], repr(body))


class TestWorkflowFiles(unittest.TestCase):
    def ci(self):
        return (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    def test_pull_request_trigger_reruns_when_the_description_is_edited(self):
        m = re.search(r"(?m)^  pull_request:\n    types: \[([^\]]*)\]", self.ci())
        self.assertIsNotNone(m, "pull_request needs an explicit types list")
        types = {t.strip() for t in m.group(1).split(",")}
        self.assertTrue({"opened", "synchronize", "reopened", "edited"} <= types, types)

    def test_ci_green_job_structure(self):
        block = job_block(self.ci(), "ci-green")
        self.assertIn("name: CI green", block)
        self.assertRegex(block, r"(?m)^    if: always\(\)\s*$")
        m = re.search(r"(?m)^    needs: \[([^\]]*)\]", block)
        self.assertIsNotNone(m)
        self.assertEqual({n.strip() for n in m.group(1).split(",")}, {"test", "pr-links"})
        self.assertIn("TEST: ${{ needs.test.result }}", block)
        self.assertIn("LINKS: ${{ needs.pr-links.result }}", block)
        self.assertIn('[ "$TEST" = success ]', script_of(block))

    def test_required_matrix_is_linux_and_windows_on_both_pythons(self):
        text = self.ci()
        block = job_block(text, "test")
        self.assertEqual(set(_flow_list(block, "os")), WANTED_OS)
        self.assertEqual(set(_flow_list(block, "python")), WANTED_PYTHON)
        self.assertEqual(matrix_problems(text), [])
        self.assertNotIn("macos", block)

    def test_test_job_has_a_timeout(self):
        block = job_block(self.ci(), "test")
        m = re.search(r"(?m)^    timeout-minutes: (\d+)\s*$", block)
        self.assertIsNotNone(m, "the test job has no job-level timeout-minutes")
        self.assertLessEqual(int(m.group(1)), 15)
        self.assertIsNone(re.search(r"timeout-minutes", job_block("jobs:\n  test:\n    runs-on: x\n", "test")))

    def test_the_matrix_check_bites(self):
        self.assertEqual(matrix_problems(self.ci()), [])
        base = "jobs:\n  test:\n    strategy:\n      matrix:\n"
        lists = '        os: [ubuntu-latest, windows-latest]\n        python: ["3.11", "3.13"]\n'
        self.assertEqual(matrix_problems(base + lists), [])
        self.assertTrue(matrix_problems(base + lists.replace("windows-latest]", "windows-latest, macos-15]")))
        self.assertTrue(matrix_problems(base + lists.replace("ubuntu-latest, ", "")))
        self.assertTrue(matrix_problems(base + lists.replace('"3.11", ', "")))
        exclude = '        exclude:\n          - os: windows-latest\n            python: "3.11"\n'
        self.assertTrue(matrix_problems(base + lists + exclude))

    def test_macos_runs_in_its_own_job_that_ci_green_does_not_wait_for(self):
        text = self.ci()
        block = job_block(text, "test-macos")
        self.assertIn("runs-on: macos-15", block)
        self.assertIn('python-version: "3.13"', block)
        self.assertNotIn("matrix", block)
        gate = job_block(text, "ci-green")
        self.assertNotIn("test-macos", gate)
        self.assertNotIn("macos", gate)

    def test_the_macos_steps_match_the_required_job(self):
        text = self.ci()

        def steps(name):
            return job_block(text, name).split("    steps:\n", 1)[1]

        norm = steps("test").replace("${{ matrix.python }}", '"3.13"')
        self.assertEqual(steps("test-macos"), norm)
        self.assertNotEqual(steps("test-macos"), norm.replace("ruff check .", "true"))

    def test_pr_links_job_runs_the_link_check(self):
        block = job_block(self.ci(), "pr-links")
        self.assertIn("scripts/check_pr_links.py", script_of(block.split("- name: Check the pull request body")[1]))
        self.assertNotIn("generate.py", block)
        self.assertIn("github.event_name == 'pull_request'", block)

    def test_job_block_helper_bites(self):
        with self.assertRaises(AssertionError):
            job_block("jobs:\n  a:\n    x: 1\n", "b")
        text = "jobs:\n  a:\n    x: 1\n  b:\n    y: 2\n"
        self.assertNotIn("y: 2", job_block(text, "a"))

    def test_ci_green_script_truth_table(self):
        sh = shutil.which("sh")
        if sh is None:
            self.skipTest("no sh on this platform")
        script = script_of(job_block(self.ci(), "ci-green"))
        cases = [
            ("success", "success", 0),
            ("success", "skipped", 0),
            ("failure", "skipped", 1),
            ("failure", "success", 1),
            ("cancelled", "skipped", 1),
            ("success", "failure", 1),
            ("success", "cancelled", 1),
            ("skipped", "skipped", 1),
        ]
        for test, link, want in cases:
            proc = subprocess.run(
                [sh, "-c", script],
                env={"TEST": test, "LINKS": link, "PATH": "/usr/bin:/bin"},
                timeout=30,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, want, f"TEST={test} LINKS={link}: {proc.stderr}")

    def workflows(self):
        found = sorted((REPO / ".github" / "workflows").glob("*.yml"))
        found.append(REPO / "templates" / "harden" / "goblin-gate.yml")  # shipped to other repos by install.py --harden
        self.assertTrue(found)  # collect loosely, assert strictly
        return found

    def test_every_action_is_pinned_to_a_commit_with_a_version_comment(self):
        for wf in self.workflows():
            self.assertEqual(unpinned_uses(wf.read_text(encoding="utf-8")), [], wf.name)

    def test_the_pin_check_bites(self):
        self.assertEqual(unpinned_uses("- uses: actions/checkout@v4\n"), ["actions/checkout@v4"])
        self.assertEqual(unpinned_uses(f"- uses: actions/checkout@{'a' * 40}\n"), ["actions/checkout@" + "a" * 40])
        self.assertEqual(unpinned_uses(f"- uses: actions/checkout@{'a' * 40} # v4.1.0\n"), [])

    def test_every_workflow_declares_permissions(self):
        for wf in self.workflows():
            self.assertRegex(wf.read_text(encoding="utf-8"), r"(?m)^permissions:", wf.name)

    def test_no_event_text_is_expanded_inside_a_run_block(self):
        self.assertTrue(run_blocks((REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")))
        for wf in self.workflows():
            for block in run_blocks(wf.read_text(encoding="utf-8")):
                self.assertNotIn("github.event", block, wf.name)
                self.assertNotIn("github.head_ref", block, wf.name)

    def test_the_run_block_check_bites(self):
        bad = (
            "steps:\n"
            "  - run: echo ${{ github.event.pull_request.title }}\n"
            "  - name: x\n"
            "    run: |\n"
            "      echo ${{ github.head_ref }}\n"
        )
        blocks = run_blocks(bad)
        self.assertEqual(len(blocks), 2)
        self.assertTrue(all("${{" in b for b in blocks))
        ok = "jobs:\n  a:\n    if: github.event_name == 'x'\n    steps:\n      - run: echo hi\n"
        self.assertEqual(run_blocks(ok), ["echo hi"])

    def test_issue_forms_have_required_fields(self):
        for name in ("task.yml", "bug.yml"):
            text = (REPO / ".github" / "ISSUE_TEMPLATE" / name).read_text(encoding="utf-8")
            self.assertIn("required: true", text, name)
            self.assertIn("Data check", text, name)
        config = (REPO / ".github" / "ISSUE_TEMPLATE" / "config.yml").read_text(encoding="utf-8")
        self.assertIn("blank_issues_enabled: false", config)


if __name__ == "__main__":
    unittest.main()


class SecurityBaselineFiles(unittest.TestCase):
    def read(self, rel):
        return (REPO / rel).read_text(encoding="utf-8")

    def test_security_workflow_scans_history_strictly_and_gates_code_scanning_on_public(self):
        text = self.read(".github/workflows/security.yml")
        self.assertIn("python scripts/secret_scan.py --history --strict", text)
        self.assertIn("fetch-depth: 0", text)
        for name in ("codeql", "dependency-review"):
            self.assertRegex(job_block(text, name), r"!github\.event\.repository\.private", name)
        self.assertNotRegex(job_block(text, "secrets"), r"(?m)^\s+if:")

    def test_dependabot_covers_github_actions_with_a_cooldown(self):
        text = self.read(".github/dependabot.yml")
        self.assertIn("package-ecosystem: github-actions", text)
        self.assertRegex(text, r"cooldown:\s*\n\s+default-days: 7")

    def test_the_hook_calls_the_scanner_in_staged_mode(self):
        hook = REPO / ".githooks" / "pre-commit"
        self.assertIn("secret_scan.py", hook.read_text(encoding="utf-8"))
        self.assertIn("--staged", hook.read_text(encoding="utf-8"))
        if sys.platform != "win32":
            self.assertTrue(hook.stat().st_mode & 0o111, "the hook is not executable")

    def test_neither_hook_reruns_the_scan_with_a_second_interpreter(self):
        # `python3 x || python x` runs the scan twice when it finds a secret, and exits 127 where python is missing.
        for hook in (REPO / ".githooks" / "pre-commit", REPO / "templates" / "harden" / "pre-commit"):
            text = hook.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"python3?\b[^\n]*\|\|\s*python", hook.name)
            self.assertIn("command -v python3", text, hook.name)
            self.assertIn("exec ", text, hook.name)

    def test_the_shipped_gate_requires_the_secret_scan_and_tolerates_only_a_skipped_link_check(self):
        text = (REPO / "templates" / "harden" / "goblin-gate.yml").read_text(encoding="utf-8")
        gate = job_block(text, "goblin-gate")
        self.assertIn("name: Goblin gate", gate)
        self.assertIn("needs: [secrets, pr-links]", gate)
        script = script_of(gate)
        self.assertIn('[ "$SECRETS" = success ]', script)
        self.assertRegex(script, r'\[ "\$LINKS" = success \] \|\| \[ "\$LINKS" = skipped \]')
        self.assertIn(".goblin/bin/secret_scan.py --history --strict", text)

    def test_gitignore_blocks_key_material(self):
        text = self.read(".gitignore")
        for pattern in (".env", "*.pem", "*.key", "*.p12", "*.pfx"):
            self.assertIn(pattern, text.split())

    def test_security_policy_names_a_private_channel_and_no_personal_details(self):
        text = self.read("SECURITY.md")
        self.assertIn("Report a vulnerability", text)
        self.assertNotRegex(text, r"@[\w.-]+\.\w+")
        self.assertNotIn("github.com/", text)

    def test_sandbox_policy_lists_every_role_and_matches_the_tool_lists(self):
        text = self.read("policies/agent-sandbox.md")
        for role in ("Gatherer", "Builder", "Inspector", "Warchief"):
            self.assertIn(f"| {role}", text)
        tools = {
            "gatherer": '["read", "search", "web"]',
            "builder": '["read", "search", "edit", "shell", "skills"]',
            "inspector": '["read", "search", "shell", "skills"]',
        }
        for role, expected in tools.items():
            self.assertIn(f"tools: {expected}", self.read(f"roles/{role}.md"), role)
        self.assertNotIn("edit", re.search(r"\| Gatherer \|[^\n]*", text).group(0).split("|")[2])
