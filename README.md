# G.O.B.L.I.N.

**Gather, Observe, Build, Launch, Inspect, Notify.** A small, portable setup for running AI coding agents (Claude Code, OpenAI Codex) on scripting work, mostly Python and some PowerShell, with a human in charge.

Status: the scaffold is complete. Roles, policies, templates, the generator, two scripting packs, the guard hook (warn mode), GitHub templates, CI and a security baseline are in place. No real task has been run through the roles yet (see the roadmap below).

## The cast

| Role | GOBLIN step | Job |
|---|---|---|
| Warchief | all six | The lead session. Briefs, dispatches, reads reports, owns approvals, pushes and the message to the human. Prompt: `templates/warchief.md` |
| Gatherer | Gather | Read-only research with sourced, labelled claims |
| Builder | Build | Writes the script test-first, safe by default; never runs it live |
| Inspector | Inspect | Independent review that proves fixes bite |

Observe, Launch and Notify are steps the Warchief and the human own. A live run, a push or a merge always needs the human's own approval.

## How it works

The idea is to let AI coding agents build small scripts for you without letting them break anything or act on their own. A few clear roles and a set of rules keep the human in charge.

1. **You approve anything real.** Pushing code, merging, deploying and running a script against a live system all wait for your own go-ahead.
2. **The Warchief coordinates.** This is the chat session you talk to. It writes a short work brief, hands it to one agent, reads the report that comes back, and gives you a one-message summary.
3. **Three agents, each with only the tools it needs.**
   - The **Gatherer** researches. It can read and search, but it cannot change anything.
   - The **Builder** writes the script and its tests. It tests with a safe dry run, and never runs the script for real or pushes.
   - The **Inspector** reviews the Builder's work independently, and proves each fix matters by undoing it and confirming a test fails.
4. **Shared rules and know-how.** Every agent follows the same policies (`policies/`) and can load extra domain guidance on demand (`packs/`), such as how to write a safe Python script.
5. **Safeguards that do not rely on anyone behaving.** A guard hook warns when a brief is missing its issue number or a model, or when the Warchief waits on a long task instead of working. A secret scanner blocks credentials from being committed. CI runs lint and tests on Linux and Windows before anything merges, and runs macOS as an additional, non-blocking check.
6. **Every change has an issue.** Work starts with a GitHub issue, every pull request links to it, and the project board shows what is open.

The workflow is called **G.O.B.L.I.N.**: Gather (find out what is needed), Observe (check the current state), Build, Launch (a safe run first, a real run only with your approval), Inspect, and Notify (report to you).

## How to change it

The rule that matters most: **edit the source files, never the generated ones.** The folders `.claude/`, `.codex/` and `.agents/` are written by a script from the sources below. After you edit a source, run:

```
python3 scripts/generate.py          # rewrite the generated files
python3 scripts/generate.py --check  # fail if they are out of date (CI runs this)
python3 -m unittest discover -s tests
ruff check . && ruff format --check .
```

On Windows use `python` or `py` in place of `python3`.

| I want to... | Edit this | Then |
|---|---|---|
| Change what a helper does or may use | `roles/<name>.md`. The top lines (`name`, `description`, `tier`, `tools`) are the settings. `tools` uses the words `read`, `search`, `web`, `edit`, `shell`, `skills`. A role only gets the tools you list. | Run the generator. If you widen a role, update `policies/agent-sandbox.md` too; a test fails when a role's tool list no longer matches what that policy and the test expect. |
| Add a new helper | Copy a file in `roles/` and change it | Run the generator |
| Add or change know-how | `packs/<name>/PACK.md` (needs `name`, `description`, `updated`) | Run the generator, then name the pack in a brief |
| Change a rule every helper follows | `policies/<name>.md` | Run the generator. A new policy file is only used once it is named in `BASE_POLICIES` or `SHELL_POLICIES` in `scripts/generate.py`. |
| Change a sentence several roles share | `fragments/<name>.md`, used in a role as a line `{{fragment:name}}`. Edit the fragment once, not the copies. | Run the generator |
| Change the job card or the foreman's prompt | `templates/brief.md`, `templates/warchief.md` | Copy `warchief.md` into the session's `CLAUDE.md` (Claude Code) or `AGENTS.md` (Codex) |
| Change which model each tier uses | `models.json`. The OpenAI entries are placeholders until you set exact ids. | The guard hook only accepts models listed here |
| Change CI or the security checks | `.github/workflows/`. Pin every action to a full commit SHA with a version comment (a test enforces it). | Open a pull request; CI must pass |

### Setting up your own checkout

```
git config core.hooksPath .githooks            # secret scan before every commit
python3 scripts/install_hooks.py               # preview the guard hook, writes nothing
python3 scripts/install_hooks.py --apply       # install it in warn mode
python3 scripts/goblin_guard.py --summary      # see what it has warned about
```

Switch the guard to blocking (`--mode block --apply`) only after the log shows its warnings are real. Details are in `docs/hooks.md`. What the repository protects, and what you must apply on GitHub yourself, is in `SECURITY.md` and `docs/security-baseline.md`.

### The house rules for changes

- Every change has a GitHub issue, and the pull request says `Closes #N` or `Refs #N`.
- Scripts use only the Python standard library (3.11 or later) and must work on macOS, Linux and Windows.
- Keep real hostnames, addresses, usernames, home paths and employer names out of every file. Use placeholders such as `host.example`, `192.0.2.10` and `/path/to`.
- Never weaken a check to make it pass. If a check is wrong, say so in the pull request.

## Layout

- `roles/` agent personas (sources). `policies/` rules appended to every role. `fragments/` shared snippets spliced in with `{{fragment:NAME}}`.
- `templates/` the Warchief prompt and the work brief. `models.json` pins model ids per host.
- `packs/` domain knowledge loaded on demand (`python-scripting`, `powershell-scripting`).
- Generated host files (`.claude/`, `.codex/`, `.agents/`) come from the sources via `python3 scripts/generate.py`; never edit them by hand. `python3 scripts/generate.py --check` fails on drift.

## Roadmap

1. Roles, policies, brief and Warchief prompt (done)
2. Generator for Claude Code and OpenAI Codex, with a drift check (done)
3. Two scripting packs (done)
4. Warn-only guard hook and its installer (done; see `docs/hooks.md`)
5. Issue and PR templates, CI, Project board setup guide (done; see `docs/board-setup.md`)
6. Security baseline: secret scan, dependabot, security workflow, sandbox policy, branch protection (done; see `SECURITY.md` and `docs/security-baseline.md`)
7. First real task through the pipeline, then decide whether the guard hook moves from warn to block (next)

## Licence

Apache-2.0. See `LICENSE` and `NOTICE`.
