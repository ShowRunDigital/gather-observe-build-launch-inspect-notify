#!/usr/bin/env python3
"""Install, update or remove the GOBLIN guard hook in Claude Code's settings.json or Codex's hooks.json.

    install_hooks.py                    preview the change to <project>/.claude/settings.json (writes nothing)
    install_hooks.py --apply            write it (keeps a timestamped backup)
    install_hooks.py --mode block --apply
    install_hooks.py --uninstall --apply
    install_hooks.py --status
    install_hooks.py --host codex --apply   the same for <project>/.codex/hooks.json

Only the GOBLIN entry is touched: every other hook and setting is kept as found. The file is replaced atomically, and
the install refuses to overwrite a settings file that is not valid JSON or that changed while it worked.
Standard library only, Python 3.11+.
"""

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MARKER = "goblin_guard.py"
DEFAULT_SCRIPT = f"scripts/{MARKER}"
MATCHER = "Agent|Task|Bash"
# Codex matches the whole tool name, and the spawn tool is `collaborationspawn_agent`, so `Agent` does not catch it.
CODEX_MATCHER = "Bash|apply_patch|mcp__.*|.*spawn_agent"
CODEX_REPORT_MATCHER = "gatherer|builder|inspector"
SETTINGS_PATHS = {"claude": ".claude/settings.json", "codex": ".codex/hooks.json"}


class InstallError(RuntimeError):
    pass


def guard_command(mode, script=DEFAULT_SCRIPT):
    """One command that works in a POSIX shell and Git Bash: try python3, fall back to python. The guard always exits
    0 (it fails open), so the fallback runs only when python3 itself is missing."""
    path = f'"$CLAUDE_PROJECT_DIR/{script}" --mode {mode}'
    return f"python3 {path} || python {path}"


def load(path):
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise InstallError(f"{path} is not valid JSON ({exc}); fix it by hand, nothing was changed") from None
    if not isinstance(data, dict):
        raise InstallError(f"{path} must hold a JSON object; nothing was changed")
    return data


def _is_ours(entry):
    hooks = entry.get("hooks") if isinstance(entry, dict) else None
    return isinstance(hooks, list) and any(isinstance(h, dict) and MARKER in str(h.get("command", "")) for h in hooks)


def codex_commands(mode, script):
    """The POSIX command and the Windows override. Codex reads exit code 2 as a deny, and Python exits 2 when it
    cannot open a script, so both forms end in success when the guard cannot start."""
    path = f'"$(git rev-parse --show-toplevel 2>/dev/null || pwd)/{script}" --host codex --mode {mode}'
    windows = (
        'python -c "import os,runpy,subprocess,sys;'
        "r=subprocess.run(['git','rev-parse','--show-toplevel'],capture_output=True,text=True).stdout.strip() or '.';"
        f"p=os.path.join(r,'{script}');sys.argv=[p,'--host','codex','--mode','{mode}'];"
        "os.path.isfile(p) and runpy.run_path(p,run_name='__main__')\""
    )
    return f"python3 {path} || python {path} || true", windows


def _entries(mode, script, host):
    if host == "claude":
        entry = {"matcher": MATCHER, "hooks": [{"type": "command", "command": guard_command(mode, script)}]}
        return {"PreToolUse": entry}
    command, windows = codex_commands(mode, script)
    handler = {"type": "command", "command": command, "commandWindows": windows}
    return {
        "PreToolUse": {"matcher": CODEX_MATCHER, "hooks": [handler]},
        "PermissionRequest": {"matcher": "Bash", "hooks": [dict(handler)]},
        "SubagentStop": {"matcher": CODEX_REPORT_MATCHER, "hooks": [dict(handler)]},
    }


def apply_change(settings, mode, uninstall=False, script=DEFAULT_SCRIPT, host="claude"):
    """Return a new settings dict with the GOBLIN entries installed, updated in place, or removed."""
    new = json.loads(json.dumps(settings))
    hooks = new.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise InstallError("'hooks' in settings is not an object; fix it by hand, nothing was changed")
    for event, entry in _entries(mode, script, host).items():
        current = hooks.setdefault(event, [])
        if not isinstance(current, list):
            raise InstallError(f"'hooks.{event}' is not a list; fix it by hand, nothing was changed")
        index = next((i for i, e in enumerate(current) if _is_ours(e)), len(current))
        current[:] = [e for e in current if not _is_ours(e)]
        if not uninstall:
            current.insert(min(index, len(current)), entry)
        if not current:
            del hooks[event]
    if not hooks:
        del new["hooks"]
    return new


def status(settings):
    for entry in (settings.get("hooks") or {}).get("PreToolUse") or []:
        if _is_ours(entry):
            cmd = entry["hooks"][0].get("command", "")
            mode = "block" if "--mode block" in cmd else "warn"
            return f"installed (mode {mode}, matcher {entry.get('matcher')!r})"
    return "not installed"


def write_atomic(path, data):
    """Replace path with data, refusing if it changed since it was read. Keeps a backup of the old file."""
    before = path.read_bytes() if path.exists() else None
    text = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".settings-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(text)
        current = path.read_bytes() if path.exists() else None
        if current != before:
            raise InstallError(f"{path} changed while installing; nothing was written, run again")
        if before is not None:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = path.with_name(f"{path.name}.bak-{stamp}")
            backup.write_bytes(before)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main(argv=None, out=None):
    out = out or sys.stdout
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--host", choices=("claude", "codex"), default="claude")
    ap.add_argument("--settings", type=Path, help="settings file (default: the host's file in this repository)")
    ap.add_argument("--mode", choices=("warn", "block"), default="warn")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--apply", action="store_true", help="write the change; without it this only previews")
    args = ap.parse_args(argv)
    path = args.settings or ROOT / SETTINGS_PATHS[args.host]
    try:
        current = load(path)
        if args.status:
            print(f"{path}: {status(current)}", file=out)
            return 0
        new = apply_change(current, args.mode, args.uninstall, host=args.host)
        if new == current:
            print(f"{path}: already up to date ({status(current)})", file=out)
            return 0
        if not args.apply:
            print(f"preview for {path} (nothing written; add --apply):", file=out)
            print(json.dumps(new, indent=2), file=out)
            return 0
        write_atomic(path, new)
    except InstallError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"{path}: {'removed' if args.uninstall else 'installed'}; now {status(new)}", file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
