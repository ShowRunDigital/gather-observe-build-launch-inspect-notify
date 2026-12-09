# G.O.B.L.I.N.

**Gather, Observe, Build, Launch, Inspect, Notify.** A small, portable setup for running AI coding agents (Claude Code, OpenAI Codex) on scripting work, mostly Python and some PowerShell, with a human in charge.

Status: early scaffold. Roles, policies and templates are written; the generator, packs, hooks and GitHub templates are next (see the roadmap below).

## The cast

| Role | GOBLIN step | Job |
|---|---|---|
| Warchief | all six | The lead session. Briefs, dispatches, reads reports, owns approvals, pushes and the message to the human. Prompt: `templates/warchief.md` |
| Gatherer | Gather | Read-only research with sourced, labelled claims |
| Builder | Build | Writes the script test-first, safe by default; never runs it live |
| Inspector | Inspect | Independent review that proves fixes bite |

Observe, Launch and Notify are steps the Warchief and the human own. A live run, a push or a merge always needs the human's own approval.

## Layout

- `roles/` agent personas (sources). `policies/` rules appended to every role. `fragments/` shared snippets spliced in with `{{fragment:NAME}}`.
- `templates/` the Warchief prompt and the work brief. `models.json` pins model ids per host.
- `packs/` domain knowledge loaded on demand (planned: `python-scripting`, `powershell-scripting`).
- Generated host files (`.claude/`, `.codex/`, `.agents/`) come from the sources via `python3 scripts/generate.py`; never edit them by hand. `python3 scripts/generate.py --check` fails on drift.

## Roadmap

1. Roles, policies, brief and Warchief prompt (done)
2. Generator for Claude Code and OpenAI Codex, with a drift check (done)
3. Two scripting packs (done)
4. Warn-only guard hook and its installer (done; see `docs/hooks.md`)
5. Issue and PR templates, CI, Project board setup guide (written; see `docs/board-setup.md`; not yet run on GitHub)

## Licence

Apache-2.0. See `LICENSE` and `NOTICE`.
