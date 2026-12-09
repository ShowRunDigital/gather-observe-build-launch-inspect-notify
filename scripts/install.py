#!/usr/bin/env python3
"""Install the GOBLIN roles, packs and Warchief prompt into another repository.

    install.py --target /path/to/project                      preview (writes nothing)
    install.py --target /path/to/project --apply              install
    install.py --target /path/to/project --update --apply     move an earlier install to this release
    install.py --target /path/to/project --status             read-only: is the install current?
    install.py --target /path/to/project --adapter both --apply

What it writes, for --adapter claude (default), codex or both:
    .claude/agents/<role>.md, .claude/skills/pack-<name>/SKILL.md      Claude Code
    .codex/agents/<role>.toml, .agents/skills/pack-<name>/SKILL.md     Codex
    CLAUDE.md or AGENTS.md   a marked Warchief block (templates/warchief.md), appended; nothing else in the file changes
    .goblin/install.json     the record of what was installed, by sha256 (commit it with the rest)

Rules:
  * Preview by default. Without --apply nothing is written, not even a directory.
  * All or nothing. If any destination collides, is unsafe, or needs --update, nothing is written (exit 3).
  * A file is replaced only with --update, and only if its bytes are exactly what the record says this tool wrote.
    A file you edited, or one that was never installed by this tool, is left alone and reported.
  * A file that already holds exactly this release's bytes is recorded as installed by this tool, so a later --update
    may replace it. Delete the record entry (or the file) first if that file is yours.
  * Symlinked destinations, a target inside this repository, the filesystem root and your home directory are refused.
  * Refuses to install from a checkout whose generated files are out of date (run scripts/generate.py).
  * Writes are atomic (temp file, then rename), and an existing file is re-read just before it is replaced.
  * The guard hook is not installed: it needs this repository's scripts/ and models.json.

Exit codes: 0 done (or preview, or current), 1 error, 2 usage, 3 refused or not current.
Standard library only, Python 3.11+. Runs on macOS, Linux and Windows.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import generate  # noqa: E402

MANIFEST = ".goblin/install.json"
BLOCK_END = "<!-- goblin-warchief:end -->"
BLOCK_RE = re.compile(
    r"^<!-- goblin-warchief:begin release (?P<release>\S+) sha256:(?P<sha>[0-9a-f]{64}) -->\n"
    r"(?P<body>.*?)\n<!-- goblin-warchief:end -->$",
    re.M | re.S,
)
MAX_BYTES = 1024 * 1024
LEAD_FILE = {"claude": "CLAUDE.md", "codex": "AGENTS.md"}
PREFIXES = {"claude": (".claude/",), "codex": (".codex/", ".agents/")}


class Refused(Exception):
    """The install cannot proceed; nothing was written."""


def sha(data: bytes | str) -> str:
    return hashlib.sha256(data.encode("utf-8") if isinstance(data, str) else data).hexdigest()


@dataclass
class Item:
    kind: str  # "file" or "block"
    rel: str
    state: str  # create, append, current, stale, collision, unsafe
    reason: str
    new: str  # new content (the whole file, or the whole file after the block change)
    digest: str  # sha256 recorded in the manifest (file bytes, or block body)
    old: bytes | None = None  # bytes read at planning time, for the re-read check


# ---------------------------------------------------------------- the target


def check_target(target: Path) -> Path:
    if not target.exists() or not target.is_dir():
        raise Refused(f"target is not an existing directory: {target}")
    real = target.resolve()
    if real.parent == real:
        raise Refused("refusing the filesystem root")
    if real == Path.home().resolve():
        raise Refused("refusing your home directory (this installer writes a project layout)")
    if real == ROOT or ROOT in real.parents:
        raise Refused("refusing to install into this repository")
    return real


def path_problem(target: Path, rel: str) -> str | None:
    """Why a destination cannot be written safely, or None."""
    cur = target
    for part in Path(rel).parts:
        cur = cur / part
        if cur.is_symlink():
            return f"{cur.relative_to(target).as_posix()} is a symlink"
        if cur.exists() and not cur.is_dir() and cur != target / rel:
            return f"{cur.relative_to(target).as_posix()} is not a directory"
    dest = target / rel
    if dest.exists() and not dest.is_file():
        return f"{rel} is not a regular file"
    return None


def writable_problem(target: Path, rel: str) -> str | None:
    """Why the directory a file would go in cannot be written, or None. Checked before any write happens."""
    cur = (target / rel).parent
    while not cur.exists() and cur != target:
        cur = cur.parent
    if not os.access(cur, os.W_OK | os.X_OK):
        return f"{cur.relative_to(target).as_posix() or '.'} is not writable"
    return None


def inside_target(rel: str) -> bool:
    """A manifest key is a canonical relative path that stays under the target."""
    if not rel or "\\" in rel or ":" in rel:
        return False
    path = PurePosixPath(rel)
    return path.as_posix() == rel and not path.is_absolute() and ".." not in path.parts


def load_manifest(target: Path) -> dict:
    path = target / MANIFEST
    if path.is_symlink():
        raise Refused(f"{MANIFEST} is a symlink")
    if not path.exists():
        return {"files": {}, "blocks": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        files, blocks = data["files"], data["blocks"]
        ok = isinstance(files, dict) and isinstance(blocks, dict)
        ok = ok and all(isinstance(k, str) and isinstance(v, str) for k, v in {**files, **blocks}.items())
        if ok and not all(inside_target(k) for k in (*files, *blocks)):
            raise Refused(f"{MANIFEST} names a path outside the project; fix or remove it")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Refused(f"{MANIFEST} is unreadable or invalid ({exc.__class__.__name__}); fix or remove it") from exc
    if not ok:
        raise Refused(f"{MANIFEST} has the wrong shape; fix or remove it")
    return {"files": dict(files), "blocks": dict(blocks)}


# ---------------------------------------------------------------- planning


def warchief_body(root: Path) -> str:
    text = (root / "templates" / "warchief.md").read_bytes().decode("utf-8").replace("\r\n", "\n")
    text = re.sub(r"\A<!--.*?-->\s*", "", text, count=1, flags=re.S)
    return text.strip()


def plan_file(target: Path, rel: str, text: str, manifest: dict) -> Item:
    new = text.encode("utf-8")
    problem = path_problem(target, rel)
    if problem:
        return Item("file", rel, "unsafe", problem, text, sha(new))
    dest = target / rel
    if not dest.exists():
        blocked = writable_problem(target, rel)
        if blocked:
            return Item("file", rel, "unsafe", blocked, text, sha(new))
        return Item("file", rel, "create", "new file", text, sha(new))
    cur = dest.read_bytes()
    if cur == new:
        return Item("file", rel, "current", "already this release", text, sha(new), cur)
    if manifest["files"].get(rel) == sha(cur):
        blocked = writable_problem(target, rel)
        if blocked:
            return Item("file", rel, "unsafe", blocked, text, sha(new), cur)
        return Item("file", rel, "stale", "installed earlier, unedited", text, sha(new), cur)
    return Item(
        "file", rel, "collision", "exists and was not installed by this tool, or was edited", text, sha(new), cur
    )


def plan_block(target: Path, rel: str, body: str, release: str, manifest: dict) -> Item:
    digest = sha(body)
    block = f"<!-- goblin-warchief:begin release {release} sha256:{digest} -->\n{body}\n{BLOCK_END}\n"
    problem = path_problem(target, rel)
    if problem:
        return Item("block", rel, "unsafe", problem, "", digest)
    dest = target / rel
    if not dest.exists():
        blocked = writable_problem(target, rel)
        if blocked:
            return Item("block", rel, "unsafe", blocked, "", digest)
        return Item("block", rel, "create", "new file with the Warchief block", block, digest)
    raw = dest.read_bytes()
    if len(raw) > MAX_BYTES:
        return Item("block", rel, "unsafe", "file is over 1 MiB", "", digest, raw)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return Item("block", rel, "unsafe", "file is not UTF-8", "", digest, raw)
    crlf = "\r\n" in text
    if crlf and re.search(r"(?<!\r)\n", text):
        return Item("block", rel, "unsafe", "file mixes line endings", "", digest, raw)
    lf = text.replace("\r\n", "\n")
    marks = lf.count("goblin-warchief:")
    found = list(BLOCK_RE.finditer(lf))
    if marks == 0:
        if not lf or lf.endswith("\n\n"):
            sep = ""
        elif lf.endswith("\n"):
            sep = "\n"
        else:
            sep = "\n\n"
        out = lf + sep + block
        blocked = writable_problem(target, rel)
        if blocked:
            return Item("block", rel, "unsafe", blocked, "", digest, raw)
        return Item("block", rel, "append", "append the Warchief block", _eol(out, crlf), digest, raw)
    if marks != 2 or len(found) != 1:
        return Item("block", rel, "unsafe", "Warchief markers are duplicated, missing or malformed", "", digest, raw)
    m = found[0]
    if sha(m.group("body")) != m.group("sha"):
        return Item("block", rel, "collision", "the block was edited (its hash no longer matches)", "", digest, raw)
    if m.group("body") == body:
        return Item("block", rel, "current", "already this text", "", digest, raw)
    out = lf[: m.start()] + block.rstrip("\n") + lf[m.end() :]
    if manifest["blocks"].get(rel) == m.group("sha"):
        blocked = writable_problem(target, rel)
        if blocked:
            return Item("block", rel, "unsafe", blocked, "", digest, raw)
        return Item("block", rel, "stale", "installed earlier, unedited", _eol(out, crlf), digest, raw)
    return Item("block", rel, "collision", "a block this tool has no record of installing", "", digest, raw)


def _eol(text: str, crlf: bool) -> str:
    return text.replace("\n", "\r\n") if crlf else text


def build_plan(root: Path, target: Path, adapters: list[str], warchief: bool) -> tuple[list[Item], dict]:
    problems = generate.drift(root)
    if problems:
        raise Refused("generated files are out of date; run scripts/generate.py first: " + "; ".join(problems[:3]))
    manifest = load_manifest(target)
    rendered = generate.render_all(root)
    items = []
    for adapter in adapters:
        for rel in sorted(rendered):
            if rel.startswith(PREFIXES[adapter]):
                items.append(plan_file(target, rel, rendered[rel], manifest))
    if warchief:
        body = warchief_body(root)
        release = generate.version(root)
        for adapter in adapters:
            items.append(plan_block(target, LEAD_FILE[adapter], body, release, manifest))
    return items, manifest


# ---------------------------------------------------------------- writing


def atomic_write(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.goblin-{os.getpid()}.tmp")
    try:
        tmp.write_bytes(data)
        if dest.exists():
            tmp.chmod(dest.stat().st_mode & 0o777)
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            tmp.unlink()


def save_manifest(target: Path, files: dict, blocks: dict) -> None:
    files = {k: v for k, v in files.items() if (target / k).is_file()}
    blocks = {k: v for k, v in blocks.items() if (target / k).is_file()}
    record = {
        "release": generate.version(ROOT),
        "files": dict(sorted(files.items())),
        "blocks": dict(sorted(blocks.items())),
    }
    text = json.dumps(record, indent=2) + "\n"
    mpath = target / MANIFEST
    if not mpath.exists() or mpath.read_text(encoding="utf-8") != text:
        atomic_write(mpath, text.encode("utf-8"))


def apply_plan(target: Path, items: list[Item], manifest: dict, update: bool) -> int:
    files, blocks = dict(manifest["files"]), dict(manifest["blocks"])
    work = [i for i in items if i.state != "current"]
    # Every check that can refuse runs before the first write, so a refusal never leaves a partial install.
    for item in work:
        dest = target / item.rel
        if item.state == "stale" and not update:
            raise Refused(f"{item.rel} needs --update")
        if item.old is not None and dest.read_bytes() != item.old:
            raise Refused(f"{item.rel} changed while installing; re-run")
        if item.state == "create" and dest.exists():
            raise Refused(f"{item.rel} appeared while installing; re-run")
    for item in items:
        if item.state == "current":
            (files if item.kind == "file" else blocks)[item.rel] = item.digest
    changed = 0
    try:
        for item in work:
            atomic_write(target / item.rel, item.new.encode("utf-8"))
            (files if item.kind == "file" else blocks)[item.rel] = item.digest
            changed += 1
    except OSError as exc:
        with contextlib.suppress(OSError):  # best effort: the failure being reported is the one that matters
            save_manifest(target, files, blocks)
        raise OSError(
            f"interrupted after {changed} of {len(work)} write(s) ({exc.__class__.__name__}: {exc}); "
            "what was written is recorded, so fix the cause and re-run to finish"
        ) from exc
    save_manifest(target, files, blocks)
    return changed


# ---------------------------------------------------------------- cli


def report(items: list[Item]) -> None:
    for item in items:
        print(f"  {item.state:9} {item.rel}  sha256:{item.digest[:12]}  ({item.reason})")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Install the GOBLIN roles, packs and Warchief prompt into a project.")
    ap.add_argument("--target", required=True, type=Path, help="the project directory to install into")
    ap.add_argument("--adapter", choices=("claude", "codex", "both"), default="claude")
    ap.add_argument("--no-warchief", action="store_true", help="skip the Warchief block in CLAUDE.md / AGENTS.md")
    ap.add_argument(
        "--update", action="store_true", help="replace files this tool installed earlier and you did not edit"
    )
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="write the changes (default is a preview)")
    mode.add_argument("--status", action="store_true", help="read-only: report whether the install is current")
    args = ap.parse_args(argv)
    adapters = ["claude", "codex"] if args.adapter == "both" else [args.adapter]
    try:
        target = check_target(args.target)
        items, manifest = build_plan(ROOT, target, adapters, not args.no_warchief)
        print(f"target: {target}   release: {generate.version(ROOT)}   adapters: {', '.join(adapters)}")
        report(items)
        bad = [i for i in items if i.state in ("collision", "unsafe")]
        stale = [i for i in items if i.state == "stale"]
        if args.status:
            return 0 if all(i.state == "current" for i in items) else 3
        if bad:
            raise Refused(f"{len(bad)} destination(s) collide or are unsafe; nothing was written")
        if stale and not args.update:
            raise Refused(
                f"{len(stale)} file(s) are from an earlier release; re-run with --update (nothing was written)"
            )
        todo = [i for i in items if i.state != "current"]
        if not args.apply:
            print(f"preview only: {len(todo)} change(s). Re-run with --apply to write them.")
            return 0
        changed = apply_plan(target, items, manifest, args.update)
        print(f"done: {changed} file(s) written." if changed else "nothing to do: already current.")
        return 0
    except Refused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 3
    except (OSError, generate.GenerateError) as exc:
        print(f"error: {exc.__class__.__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
