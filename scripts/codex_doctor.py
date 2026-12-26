#!/usr/bin/env python3
"""Check that GOBLIN is really in force for Codex in a project, and optionally start Codex only if it is.

Codex skips an untrusted or changed hook without an error, so this asks Codex itself (`codex app-server`) which hooks
it will run, which models the account can use and which permission settings are in effect. It then tries to read a
throwaway `.env` file in the Codex sandbox, which must be refused. Only those two temporary files are written.

    codex_doctor.py [--project DIR]                 report; exit 0 all good, 1 something is off, 2 could not ask Codex
    codex_doctor.py [--project DIR] --launch [ARGS] run the checks, then start `codex ARGS` only if they all pass

Standard library only, Python 3.11+.
"""

import argparse
import json
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

GUARD = "goblin_guard.py"
EVENTS = ("preToolUse", "permissionRequest", "subagentStop")
TRUSTED = {"trusted", "managed"}
TIMEOUT_SECONDS = 60
PROFILE = "goblin"
# Only these may follow --launch. Anything else could replace the sandbox, the config or the hook trust checks.
SAFE_FLAGS = {"--search", "--no-alt-screen", "--last"}
SAFE_VALUE_FLAGS = {"-m", "--model", "-a", "--ask-for-approval"}
SESSION_COMMANDS = {"resume", "fork"}
MATCHERS = {
    "preToolUse": "Bash|apply_patch|mcp__.*|.*spawn_agent",
    "permissionRequest": "Bash",
    "subagentStop": "gatherer|builder|inspector",
}
ROOT_EXPR = r'"\$\(git rev-parse --show-toplevel 2>/dev/null \|\| pwd\)/(?:scripts|\.goblin/bin)/goblin_guard\.py"'
RUN_EXPR = ROOT_EXPR + r" --host codex --mode (?:warn|block)"
COMMAND_RE = re.compile(rf"python3 {RUN_EXPR} \|\| python {RUN_EXPR} \|\| true")
# Windows runs the other variant: a python -c loader naming the same script, host and mode.
WINDOWS_RE = re.compile(
    r"""python -c "import os,runpy,subprocess,sys;[^"]*/goblin_guard\.py'\);"""
    r'''sys\.argv=\[p,'--host','codex','--mode','(?:warn|block)'\];[^"]*"'''
)


class CannotAsk(Exception):
    """Codex could not be queried."""


def query(codex, project, timeout=TIMEOUT_SECONDS):
    """Return (hooks, model ids, effective config) as Codex reports them for the project."""
    requests = [
        {"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "goblin-doctor", "version": "1"}}},
        {"method": "initialized"},
        {"id": 2, "method": "hooks/list", "params": {"cwds": [str(project)]}},
        {"id": 3, "method": "model/list", "params": {"includeHidden": True}},
        {"id": 4, "method": "config/read", "params": {"cwd": str(project)}},
    ]
    try:
        proc = subprocess.Popen(  # noqa: S603 - the resolved codex binary with fixed arguments
            [codex, "app-server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="utf-8",
        )
    except OSError as exc:
        raise CannotAsk(f"could not start codex app-server ({type(exc).__name__})") from None
    lines = queue.Queue()

    def pump():
        for line in proc.stdout:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=pump, daemon=True).start()
    answers, deadline = {}, time.monotonic() + timeout
    try:
        for request in requests:
            proc.stdin.write(json.dumps(request) + "\n")
        proc.stdin.flush()
        while not {2, 3, 4} <= answers.keys():
            try:
                line = lines.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                raise CannotAsk("codex app-server did not answer in time") from None
            if line is None:
                raise CannotAsk("codex app-server closed before answering")
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if message.get("id") in (2, 3, 4) and "method" not in message:
                if "result" not in message:
                    raise CannotAsk("codex app-server refused a request; update Codex")
                answers[message["id"]] = message["result"]
    except OSError as exc:
        raise CannotAsk(f"lost codex app-server ({type(exc).__name__})") from None
    finally:
        proc.kill()
        proc.wait()
    try:
        hooks = [h for entry in answers[2]["data"] for h in entry["hooks"]]
        models = {m["model"] for m in answers[3]["data"]}
        config = dict(answers[4]["config"])
    except (KeyError, TypeError):
        raise CannotAsk("codex app-server answered in a shape this script does not know") from None
    return hooks, models, config


def hook_problems(hooks):
    problems = []
    for event in EVENTS:
        ours = [h for h in hooks if h.get("eventName") == event and GUARD in str(h.get("command", ""))]
        exact = [
            h
            for h in ours
            if (COMMAND_RE.fullmatch(str(h.get("command"))) or WINDOWS_RE.fullmatch(str(h.get("command"))))
            and h.get("matcher") == MATCHERS[event]
        ]
        if ours and not exact:
            problems.append(f"the GOBLIN {event} hook is not as installed: re-run the installer, then /hooks")
            continue
        ours = exact
        if not ours:
            problems.append(f"no GOBLIN {event} hook: install with --harden, and trust the project in Codex")
        elif not any(h.get("enabled") and h.get("trustStatus") in TRUSTED for h in ours):
            state = ours[0].get("trustStatus") if ours[0].get("enabled") else "disabled"
            problems.append(f"the GOBLIN {event} hook is {state}: run /hooks in Codex and trust it")
    return problems


def config_problems(config):
    problems = []
    if config.get("sandbox_mode") is not None:
        problems.append("sandbox_mode is set, so Codex ignores the permission profile: remove it from your config")
    if config.get("default_permissions") != PROFILE:
        problems.append(
            f"the `{PROFILE}` permission profile is not in effect: install with --harden and trust the project"
        )
    return problems


def canary(codex, project, run=subprocess.run):
    """Problems found by trying to read a throwaway secret file inside the Codex sandbox."""
    folder = project / ".goblin-state"
    secret, plain = folder / ".env.goblin-canary", folder / "goblin-canary"
    try:
        folder.mkdir(exist_ok=True)
        secret.write_text("canary", encoding="utf-8")
        plain.write_text("canary", encoding="utf-8")

        def reads(path):
            code = "import sys; sys.stdout.write(open(sys.argv[1]).read())"
            done = run(
                [codex, "sandbox", "--", sys.executable, "-c", code, str(path)],
                cwd=project,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=TIMEOUT_SECONDS,
            )
            return "canary" in done.stdout

        if not reads(plain):
            return ["could not run a test command in the Codex sandbox"]
        return ["the Codex sandbox can read a .env file"] if reads(secret) else []
    except (OSError, subprocess.SubprocessError) as exc:
        return [f"could not test the Codex sandbox ({type(exc).__name__})"]
    finally:
        for path in (secret, plain):
            path.unlink(missing_ok=True)


def unsafe_argument(extra):
    """The first word after --launch that is not known to be harmless, or None. A word is allowed only if it is a
    listed flag, `resume` or `fork` and what follows them, or a prompt (it has a space, so it is no subcommand)."""
    words, session = iter(extra), False
    for word in words:
        if word in SAFE_VALUE_FLAGS:
            next(words, None)
        elif word.startswith("-"):
            if word not in SAFE_FLAGS:
                return word
        elif word in SESSION_COMMANDS:
            session = True
        elif not session and " " not in word:
            return word
    return None


def model_problems(project, models):
    path = project / ".goblin" / "models.json"
    if not path.is_file():
        path = project / "models.json"
    try:
        tiers = json.loads(path.read_text(encoding="utf-8"))["tiers"]
        wanted = sorted({tier["openai"] for tier in tiers.values()})
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ["cannot read the OpenAI model ids from models.json"]
    return [f"model {m} is not available to this Codex account or version" for m in wanted if m not in models]


def file_problems(project):
    wanted = [f".codex/agents/{role}.toml" for role in ("gatherer", "builder", "inspector")]
    wanted += ["AGENTS.md", ".codex/rules/goblin.rules", ".codex/config.toml"]
    return [f"{rel} is missing" for rel in wanted if not (project / rel).is_file()]


def main(argv=None, out=None, ask=query, run=subprocess.call, probe=canary):
    out = out or sys.stdout
    argv = list(sys.argv[1:] if argv is None else argv)
    extra = []
    if "--launch" in argv:  # everything after --launch belongs to codex
        at = argv.index("--launch")
        argv, extra, launch = argv[:at], argv[at + 1 :], True
    else:
        launch = False
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--project", type=Path, default=Path("."))
    args = ap.parse_args(argv)
    project = args.project.resolve()
    if (bad := unsafe_argument(extra)) is not None:
        print(f"error: {bad!r} is not allowed after --launch: it could switch off a guardrail", file=sys.stderr)
        return 2
    codex = shutil.which("codex")
    if not codex:
        print("error: codex is not on PATH", file=sys.stderr)
        return 2
    try:
        hooks, models, config = ask(codex, project)
    except CannotAsk as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    problems = file_problems(project) + hook_problems(hooks) + model_problems(project, models)
    problems += config_problems(config) + probe(codex, project)
    for problem in problems:
        print(f"FAIL {problem}", file=out)
    if problems:
        if launch:
            print("Codex was not started.", file=out)
        return 1
    print(
        "ok: hooks trusted, secret files unreadable in the sandbox, agent files and rules present, models available",
        file=out,
    )
    if launch:
        out.flush()
        return run([codex, "--cd", str(project), *extra])
    return 0


if __name__ == "__main__":
    sys.exit(main())
