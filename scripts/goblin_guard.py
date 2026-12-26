#!/usr/bin/env python3
"""GOBLIN guard: a Claude Code and OpenAI Codex hook that checks dispatches and the Warchief's waits.

On Codex (`--host codex`) the brief reaches the hook encrypted but the spawn's `task_name` does not, so a role
agent's task name must start with its issue number (`issue31_build`). The report is checked again afterwards (rule
`report-no-issue`; block mode sends it back once). A request to run a command that names a secret file outside the
sandbox is denied (rule `secret-approval`). Codex agent files cannot list tools, so the guard also holds each role to
its tool list (rules `role-tool` and `role-spawn`). Those two deny in warn mode too, as a tool list does in Claude
Code.

Warn mode (the default) allows everything and tells the session what it got wrong. Block mode denies the call.
It is a speed bump and an audit trail, not a security boundary: a brief is model-written text, so any line in it can
be typed by a model that a prompt injection has talked into it.

Rules (names appear in messages and in the log):
  no-model, inherit-model, unapproved-model   a dispatch must name an exact standard or cheap model (models.json)
  no-issue, issue-placeholder                 a dispatch brief needs a line `issue: owner/repo#N` with N >= 1
  lead-wait                                   the lead must not block on `gh run watch`, `sleep`, polling loops

The issue check is format only: it does not ask GitHub whether the issue exists. Fails open: if the event cannot be
read, the call is allowed with a visible warning. Standard library only, Python 3.11+, runs on macOS, Linux, Windows.

    goblin_guard.py [--host claude|codex] [--mode warn|block]
                                             read one hook event on stdin, print the verdict (or nothing)
    goblin_guard.py --summary [--project D]  print counts from the decision log
"""

import argparse
import json
import os
import re
import shlex
import sys
import tomllib
from collections import Counter
from datetime import UTC, datetime
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DISPATCH_TOOLS = {"Agent", "Task"}
SHELL_TOOLS = {"Bash"}
CODEX_SPAWN_SUFFIX = "spawn_agent"  # observed as `collaborationspawn_agent` on codex-cli 0.180.0
ROLES = {"gatherer", "builder", "inspector"}
# What each role's `tools:` line in roles/ leaves out, as Codex tool names. A test keeps this in step with roles/.
ROLE_DENIED_TOOLS = {"gatherer": {"apply_patch"}, "inspector": {"apply_patch"}, "builder": set()}
ALWAYS_DENY = {"role-tool", "role-spawn", "read-only-shell", "secret-approval", "secret-read", "force-push"}
TASK_ISSUE_RE = re.compile(r"issue_?(\d+)(?:_|$)")
# Codex reads files through the shell, so a role that may read but has no shell keeps it for these commands only.
READ_ONLY_ROLES = {"gatherer"}
READ_COMMANDS = {"cat", "grep", "head", "ls", "nl", "pwd", "rg", "tail", "wc"}
SED_PRINT_RE = re.compile(r"\d+(,\d+)?p")
# Flags that make a search read hidden or ignored files, which is where secrets usually sit.
WIDE_SEARCH_RE = {
    "grep": re.compile(r"--(recursive|dereference-recursive|directories)(=|$)|-[A-Za-z]*[rRd]"),
    # A glob given to rg overrides its hidden and ignore filtering.
    "rg": re.compile(r"--(hidden|no-ignore[a-z-]*|unrestricted|glob|iglob)(=|$)|-[A-Za-z]*[u.g]"),
}
RG_RUNS_PROGRAMS_RE = re.compile(r"--(pre|pre-glob|hostname-bin|search-zip)(=|$)|-[A-Za-z]*z")
# Case is ignored: on macOS and Windows `.ENV` opens the same file as `.env`.
PROTECTED_PATH_RE = re.compile(
    r"(^|/)(\.env(\.[^/]*)?|\.envrc|\.ssh|\.aws|\.netrc|\.pgpass|\.npmrc|\.git-credentials|credentials\.json"
    r"|id_(rsa|dsa|ecdsa|ed25519)[^/]*|[^/]*\.(pem|key|p12|pfx)"
    r"|\.codex/auth\.json|\.config/gh/hosts\.yml|\.docker/config\.json|\.kube/config|\.git/config)(/|$)",
    re.I,
)
# A hidden-file wildcard such as `.en*` is refused when it could expand to one of these.
HIDDEN_PROTECTED = (".env", ".env.local", ".envrc", ".ssh", ".aws", ".netrc")
NAMED_PROTECTED = ("id_rsa", "id_ed25519", "id_ecdsa", "credentials")
CLAUDE_WAIT_ADVICE = "rerun it with run_in_background, or hand the wait to a monitor agent"
CODEX_WAIT_ADVICE = "start it with a short yield so it keeps running as a background terminal, and check back"
ALIASES = {"sonnet", "haiku"}  # the standard and cheap tiers; opus and fable are the gated tier
LOG_NAME = ".goblin-state/guard-log.jsonl"
MIN_REASON_CHARS = 12
SLEEP_THRESHOLD_SECONDS = 10

ISSUE_RE = re.compile(r"^[ \t]*issue:[ \t]*(?P<repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#(?P<num>\d+)[ \t]*$", re.M | re.I)
ISSUE_LINE_RE = re.compile(r"^[ \t]*issue:", re.M | re.I)
MODEL_LINE_RE = re.compile(r"^[ \t]*model:[ \t]*(?P<model>\S+)[ \t]*$", re.M | re.I)
AGENT_MODEL_RE = re.compile(r"^model:[ \t]*(?P<model>\S+)[ \t]*$", re.M)

# A command word counts only at command position: the start, after ; & | ( { ` or a newline, after do/then/else.
POS = r"(?:^|[;&|(){`\n]|\$\(|\b(?:do|then|else)\b)[ \t]*(?:\w+=\S*[ \t]+)*"
GH_RUN_WATCH_RE = re.compile(POS + r"gh[ \t]+run[ \t]+watch\b", re.M)
GH_CHECKS_WATCH_RE = re.compile(POS + r"gh[ \t]+pr[ \t]+checks\b[^\n;&|]*?(?:--watch\b|[ \t]-w\b)", re.M)
SLEEP_RE = re.compile(
    POS + r"(?:sleep[ \t]+(?P<arg>[^\s;&|)]+)|Start-Sleep[ \t]+(?:-Seconds[ \t]+)?(?P<ps>[^\s;&|)]+))", re.M
)
LOOP_RE = re.compile(POS + r"(?:while|until|for)\b", re.M)
EXEMPT_RE = re.compile(r"#[ \t]*lead-wait:[ \t]*ok[ \t]*-[ \t]*(?P<reason>.+)$", re.M)


def allowed_models(root=ROOT):
    """Exact model ids from models.json plus the cheap and standard aliases. Never inherit."""
    ids = set(ALIASES)
    try:
        tiers = json.loads((Path(root) / "models.json").read_text(encoding="utf-8"))["tiers"]
        for tier in tiers.values():
            ids.update(v for v in tier.values() if isinstance(v, str) and not v.startswith("TODO"))
    except (OSError, ValueError, KeyError, AttributeError):
        pass  # no models.json: only the aliases count; the finding below says what is wrong
    return ids


def agent_file_model(project, subagent_type):
    """The model pinned in .claude/agents/<type>.md, or None when there is no such file or no model line."""
    if not isinstance(subagent_type, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", subagent_type):
        return None
    path = Path(project) / ".claude" / "agents" / f"{subagent_type}.md"
    try:
        head = path.read_text(encoding="utf-8").split("---")[1]
    except (OSError, IndexError):
        return None
    m = AGENT_MODEL_RE.search(head)
    return m.group("model") if m else None


def codex_project(cwd):
    """The nearest directory at or above cwd that holds .codex or .git; cwd itself when none does."""
    start = Path(cwd)
    return next((d for d in (start, *start.parents) if (d / ".codex").is_dir() or (d / ".git").exists()), start)


def codex_agent_model(project, agent_type):
    """The model pinned in .codex/agents/<type>.toml, or None."""
    if not isinstance(agent_type, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", agent_type):
        return None
    try:
        data = tomllib.loads((Path(project) / ".codex" / "agents" / f"{agent_type}.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    model = data.get("model")
    return model if isinstance(model, str) else None


def model_findings(model, root, advice):
    model = model.strip().strip("\"'") if isinstance(model, str) else None
    if not model:
        return [("no-model", f"the dispatch names no model; {advice}")]
    if model.lower() == "inherit":
        return [("inherit-model", "`inherit` can silently become the expensive model; name an exact model")]
    if model not in allowed_models(root) and model.lower() not in ALIASES:
        why = f"model {model!r} is not in models.json (or is the gated tier); it needs the human's recorded OK"
        return [("unapproved-model", why)]
    return []


def codex_dispatch_findings(tool_input, project, root=ROOT):
    # A model in the agent file takes precedence over one passed to the spawn call.
    model = codex_agent_model(project, tool_input.get("agent_type")) or tool_input.get("model")
    found = model_findings(model, root, "set `agent_type` to a role agent that pins one, or pass `model`")
    if tool_input.get("agent_type") in ROLES:
        task = tool_input.get("task_name")
        number = TASK_ISSUE_RE.match(task) if isinstance(task, str) else None
        if not number:
            found.append(("no-issue", "start `task_name` with the issue number, for example `issue31_build`"))
        elif int(number.group(1)) == 0:
            found.append(("issue-placeholder", "issue 0 is a placeholder; put the real issue number in `task_name`"))
    return found


# Commands that put a file's contents somewhere. Others (git check-ignore .env, ls) may name a secret file.
# Words that run another command: the reader behind them is what counts.
WRAPPERS = {"env", "time", "command", "builtin", "exec", "xargs", "sudo", "nice", "nohup", "bash", "sh", "zsh"}
CONTENT_COMMANDS = {"awk", "base64", "cat", "cp", "grep", "head", "less", "more", "nl", "od", "rg", "sed", "source"}
CONTENT_COMMANDS |= {"scp", "strings", "tail", "type", "xxd", "Get-Content", "gc", "sort", "diff", "tr", "cut", "tac"}
CONTENT_COMMANDS |= {"jq", "vim", "vi", "nano", "curl", "bat", "rev", "uniq", "comm", "paste", "dd", "tar", "zip"}
EXAMPLE_ENV_RE = re.compile(r"\.env\.(example|sample|template)$")


def could_expand_to_protected(part):
    """True when a wildcard path component could name a protected file. A bare `*` or `*.md` is not flagged."""
    if not any(c in part for c in "*?["):
        return False
    if part.startswith("."):
        return any(fnmatch(name, part) for name in HIDDEN_PROTECTED)
    stem, dot, ext = part.rpartition(".")
    if dot and any(fnmatch(e, ext) for e in ("pem", "key")):
        return True
    return len(re.sub(r"\[[^\]]*\]|[*?]", "", part)) >= 2 and any(fnmatch(name, part) for name in NAMED_PROTECTED)


def is_protected_word(word):
    """True for a protected path, also when it is glued to a flag (`--glob=.env`, `-g.env`, `f=@.env`)."""
    values = [word, word.rsplit("=", 1)[-1].lstrip("@")]
    if word.startswith("-") and not word.startswith("--"):
        values.append(word[2:])
    for value in values:
        if PROTECTED_PATH_RE.search(value) and not EXAMPLE_ENV_RE.search(value):
            return True
        if any(could_expand_to_protected(part) for part in value.lower().split("/")):
            return True
    return False


def shell_text(command):
    """The command with the quoting a shell would remove taken out, so `.e''nv` reads as `.env`."""
    return command.replace("'", "").replace('"', "").replace("\\", "")


def names_protected_file(text):
    words = re.split(r"[\s\"'`=;|&<>(){},]+", text)
    return any(is_protected_word(w) for w in words)


def reads_contents(part):
    """True when this part runs a command that reads a file, also behind `env`, `bash -c`, `(` and the like."""
    for word in part.split():
        name = word.lstrip("({").rsplit("/", 1)[-1]
        if name and name not in WRAPPERS and not name.startswith("-") and "=" not in name:
            return name == "." or name in CONTENT_COMMANDS or "<" in part
    return False


def is_force_push(part):
    """True for `git push` with a force flag or a `+` refspec, wherever it sits on the line."""
    words = [w.lstrip("({").rstrip(")}") for w in part.split()]
    while words and (not words[0] or words[0] in WRAPPERS or words[0].startswith("-") or "=" in words[0]):
        words = words[1:]
    if not words or words[0].rsplit("/", 1)[-1] != "git":
        return False
    rest = words[1:]
    while rest and rest[0].startswith("-"):  # git's own options, before the subcommand
        rest = rest[2:] if rest[0] in ("-C", "-c", "--git-dir", "--work-tree") else rest[1:]
    if not rest or rest[0] != "push":
        return False
    return any(a.startswith(("--force", "+", "--mirror")) or re.match(r"-[A-Za-z]*f", a) for a in rest[1:])


def force_push_findings(event):
    """Command rules match only the start of a command, so `git push origin main --force` gets past them."""
    args = event.get("tool_input")
    command = args.get("command") if isinstance(args, dict) else None
    if event.get("tool_name") != "Bash" or not isinstance(command, str):
        return []
    if not any(is_force_push(p) for p in re.split(r"[;|&\n]+", shell_text(command))):
        return []
    return [("force-push", "a force push rewrites published history. Ask the user to run it themselves.")]


def protected_file_findings(event):
    """A second layer under the sandbox profile, which `-s` switches off and which never covers MCP tools."""
    tool, args = event.get("tool_name"), event.get("tool_input")
    if not isinstance(tool, str) or not isinstance(args, dict):
        return []
    if tool == "Bash":
        command = args.get("command")
        parts = re.split(r"[;|&\n]+", shell_text(command)) if isinstance(command, str) else []
        hit = any(reads_contents(p) and names_protected_file(p) for p in parts)
    elif tool.startswith("mcp__"):
        hit = names_protected_file(json.dumps(args).replace("\\n", " "))
    else:
        hit = False
    return [("secret-read", "this reads a file that may hold secrets; ask the human for what you need")] if hit else []


def approval_findings(event):
    """Codex is about to ask the human to run something outside the sandbox, where the secret-file denials end."""
    command = (event.get("tool_input") or {}).get("command")
    if isinstance(command, str) and any(is_protected_word(w) for w in re.split(r"[\s=;|&<>()]+", shell_text(command))):
        return [("secret-approval", "this would run outside the sandbox and names a secret file")]
    return []


def is_read_only(command):
    """True for one plain read command. Anything that could chain, redirect, expand or run a program is refused. This
    reads the text of a command, so it is a filter and not a sandbox."""
    if not isinstance(command, str) or any(c in command for c in "$`\\\n\r{}"):
        return False
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""
        words = list(lexer)
    except ValueError:  # unbalanced quotes
        return False
    if not words or any(w and all(c in "();<>|&" for c in w) for w in words):
        return False
    name, args = words[0], words[1:]
    follows = name == "tail" and any(re.match(r"-[A-Za-z]*[fF]|--follow", a) for a in args)
    if follows or any(a.startswith("/dev/") for a in args):
        return False  # these never finish
    if any(is_protected_word(a) for a in args):
        return False
    if name == "sed":  # only `sed -n 1,80p file`: other sed scripts can write files and run commands
        return (
            len(args) >= 2
            and args[0] == "-n"
            and bool(SED_PRINT_RE.fullmatch(args[1]))
            and not any(a.startswith("-") for a in args[2:])
        )
    if name == "rg" and any(RG_RUNS_PROGRAMS_RE.match(a) for a in args):
        return False
    if name in WIDE_SEARCH_RE and any(WIDE_SEARCH_RE[name].match(a) for a in args):
        return False
    return name in READ_COMMANDS


def role_findings(event):
    """A role sub-agent using a tool its role does not list. None of the roles lists MCP tools or agent dispatch."""
    role, tool = event.get("agent_type"), event.get("tool_name")
    if not event.get("agent_id") or role not in ROLES or not isinstance(tool, str):
        return []
    if tool.endswith(CODEX_SPAWN_SUFFIX):
        return [("role-spawn", f"the {role} never dispatches agents; report back to the lead instead")]
    if tool in ROLE_DENIED_TOOLS[role] or tool.startswith("mcp__"):
        return [("role-tool", f"the {role} role does not have {tool}; report what you could not do under OPEN")]
    command = (event.get("tool_input") or {}).get("command")
    if tool == "Bash" and role in READ_ONLY_ROLES and not is_read_only(command):
        allowed = ", ".join(sorted(READ_COMMANDS))
        why = f"the {role} may only read: one of {allowed} or `sed -n 1,80p FILE`, with no pipes, redirects, "
        return [("read-only-shell", why + "variables or secret files. Search folders with `rg`, not `grep -r`")]
    return []


def report_findings(event):
    """A role agent's report must carry the issue it worked on. This runs after the work, so it can only warn."""
    text = event.get("last_assistant_message")
    if event.get("agent_type") not in ROLES or not isinstance(text, str):
        return []
    for m in re.finditer(r"^ISSUE:[ \t]*[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#(\d+)\b", text, re.M):
        if int(m.group(1)) > 0:
            return []
    why = (
        "the report has no `ISSUE: owner/repo#N` line. Add the issue the brief named. If it named none, say "
        "`ISSUE: none in brief`; never make one up"
    )
    return [("report-no-issue", why)]


def dispatch_findings(tool_input, project, root=ROOT):
    prompt = tool_input.get("prompt") if isinstance(tool_input.get("prompt"), str) else ""
    found = []

    model = tool_input.get("model")
    if not (isinstance(model, str) and model.strip()):
        m = MODEL_LINE_RE.search(prompt)
        model = m.group("model") if m else agent_file_model(project, tool_input.get("subagent_type"))
    found += model_findings(model, root, "add a `model:` line, or use a role agent that pins one")

    issues = list(ISSUE_RE.finditer(prompt))
    if not issues:
        why = "an `issue:` line is not in the form owner/repo#N" if ISSUE_LINE_RE.search(prompt) else "no `issue:` line"
        found.append(("no-issue", f"{why}; every dispatch needs `issue: owner/repo#N` (no hidden work)"))
    elif all(i.group("repo").lower() == "owner/repo" or int(i.group("num")) == 0 for i in issues):
        found.append(("issue-placeholder", "the `issue:` line is still the template placeholder; name the real issue"))
    return found


def _seconds(arg):
    """Seconds a sleep argument means, or None when it cannot be read (an unreadable argument counts as long)."""
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([smhd]?)", arg or "")
    if not m:
        return None
    return float(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]


def wait_findings(command, background, advice=CLAUDE_WAIT_ADVICE):
    if background or not isinstance(command, str):
        return []
    exempt = EXEMPT_RE.search(command)
    if exempt and len(exempt.group("reason").strip()) >= MIN_REASON_CHARS:
        return []
    found = []
    if GH_RUN_WATCH_RE.search(command) or GH_CHECKS_WATCH_RE.search(command):
        found.append("watches CI in the foreground")
    sleeps = [m.group("arg") or m.group("ps") for m in SLEEP_RE.finditer(command)]
    if sleeps and LOOP_RE.search(command):
        found.append("polls in a loop with sleep")
    elif any((s := _seconds(a)) is None or s >= SLEEP_THRESHOLD_SECONDS for a in sleeps):
        found.append(f"sleeps {SLEEP_THRESHOLD_SECONDS} seconds or more")
    if not found:
        return []
    why = "; ".join(found)
    return [
        (
            "lead-wait",
            f"this command {why}. The lead never waits: {advice}. If a foreground wait is intended, add "
            "`# lead-wait: ok - <reason>`",
        )
    ]


def is_dispatch(tool, host):
    if host == "codex":
        return isinstance(tool, str) and tool.endswith(CODEX_SPAWN_SUFFIX)
    return tool in DISPATCH_TOOLS


def evaluate(event, root=ROOT, host="claude"):
    """The list of (rule, message) findings for one hook event."""
    tool = event.get("tool_name")
    tool_input = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    cwd = event.get("cwd")
    project = (cwd if isinstance(cwd, str) else None) or os.environ.get("CLAUDE_PROJECT_DIR") or "."
    if host == "codex" and event.get("hook_event_name") == "SubagentStop":
        return report_findings(event)
    if host == "codex" and event.get("hook_event_name") == "PermissionRequest":
        return approval_findings(event)
    if host == "codex":
        found = role_findings(event) or protected_file_findings(event) or force_push_findings(event)
        if found:
            return found
    if is_dispatch(tool, host):
        if host == "codex":
            return codex_dispatch_findings(tool_input, codex_project(project), root)
        return dispatch_findings(tool_input, project, root)
    if tool in SHELL_TOOLS:
        if event.get("agent_id") or event.get("agent_type"):  # a subagent may watch; only the lead may not
            return []
        advice = CODEX_WAIT_ADVICE if host == "codex" else CLAUDE_WAIT_ADVICE
        return wait_findings(tool_input.get("command"), tool_input.get("run_in_background") is True, advice)
    return []


def render(findings, mode, event_name="PreToolUse", sent_back=False):
    """The JSON the hook prints, or an empty string for a clean call."""
    if not findings:
        return ""
    reason = "goblin guard: " + "; ".join(f"[{rule}] {msg}" for rule, msg in findings)
    if event_name == "PermissionRequest":
        decision = {"behavior": "deny", "message": reason}
        return json.dumps({"hookSpecificOutput": {"hookEventName": event_name, "decision": decision}})
    if event_name != "PreToolUse":  # after the fact: there is no call to deny, but the agent can be sent back once
        if mode == "block" and not sent_back:
            return json.dumps({"decision": "block", "reason": reason})
        return json.dumps({"systemMessage": reason})
    if mode == "block" or any(rule in ALWAYS_DENY for rule, _ in findings):
        return json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        )
    return json.dumps(
        {
            "systemMessage": f"{reason} (warn mode: allowed)",
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "additionalContext": f"{reason}. Fix this in the next brief or command.",
            },
        }
    )


def _log_tool(event, host):
    tool = event.get("tool_name")
    if event.get("hook_event_name") == "SubagentStop":
        return "SubagentStop"
    if is_dispatch(tool, host):
        return "Agent" if host == "codex" else tool
    if isinstance(tool, str) and tool.startswith("mcp__"):
        return "mcp"  # the server and tool names stay out of the log
    return tool if tool in SHELL_TOOLS | {"apply_patch"} else "other"


def _decision(event, mode, findings):
    if event.get("hook_event_name") == "SubagentStop":
        return "sent-back" if mode == "block" and not event.get("stop_hook_active") else "warn"
    return "deny" if mode == "block" or any(rule in ALWAYS_DENY for rule, _ in findings) else "warn"


def log_decision(project, event, findings, mode, host="claude"):
    """Append one counts-only line: no prompt, command or path text ever goes in the log. Best effort."""
    args = event.get("tool_input") or {}
    st = event.get("subagent_type") or args.get("subagent_type") or args.get("agent_type") or event.get("agent_type")
    if any(rule in ALWAYS_DENY for rule, _ in findings):
        st = event.get("agent_type")  # who broke the rule, not the role the call asked for
    st = st if isinstance(st, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", st) else None
    record = {
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "tool": _log_tool(event, host),
        "role": st,
        "mode": mode,
        "rules": [r for r, _ in findings],
        "decision": "allow" if not findings else _decision(event, mode, findings),
    }
    try:
        path = Path(project) / LOG_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(record) + "\n")
    except OSError:
        pass


def summary(project):
    path = Path(project) / LOG_NAME
    if not path.is_file():
        return "no decisions logged yet"
    decisions, rules, total = Counter(), Counter(), 0
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        total += 1
        decisions[rec.get("decision")] += 1
        rules.update(rec.get("rules", []))
    out = [f"{total} checked calls: " + ", ".join(f"{k}={v}" for k, v in sorted(decisions.items()))]
    out += [f"  {rule}: {n}" for rule, n in rules.most_common()]
    return "\n".join(out)


def main(argv=None, stdin=None, stdout=None):
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--mode", choices=("warn", "block"), default=os.environ.get("GOBLIN_GUARD_MODE", "warn"))
    ap.add_argument("--host", choices=("claude", "codex"), default="claude")
    ap.add_argument("--summary", action="store_true", help="print counts from the decision log and exit")
    ap.add_argument("--project", default=os.environ.get("CLAUDE_PROJECT_DIR", "."))
    try:
        args, _ = ap.parse_known_args(argv)  # unknown words are ignored: the hook must never fail on its command line
    except SystemExit:
        args = argparse.Namespace(mode="warn", summary=False, project=".", host="claude")
    if args.summary:
        print(summary(args.project), file=stdout)
        return 0
    try:
        event = json.loads(stdin.read())
        if not isinstance(event, dict):
            raise ValueError("event is not an object")
        findings = evaluate(event, host=args.host)
    except Exception as exc:  # a hook must fail open and say so
        msg = f"goblin guard: could not check this call ({type(exc).__name__}); allowed without a check"
        print(json.dumps({"systemMessage": msg}), file=stdout)
        return 0
    if findings or is_dispatch(event.get("tool_name"), args.host):
        cwd = event.get("cwd")
        project = cwd if isinstance(cwd, str) and cwd and "\0" not in cwd else args.project
        if args.host == "codex":
            project = codex_project(project)
        log_decision(project, event, findings, args.mode, args.host)
    event_name = event.get("hook_event_name") or "PreToolUse"
    out = render(findings, args.mode, event_name, event.get("stop_hook_active") is True)
    if out:
        print(out, file=stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
