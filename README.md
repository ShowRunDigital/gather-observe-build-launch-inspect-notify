# G.O.B.L.I.N.

**Gather, Observe, Build, Launch, Inspect, Notify.** A small, portable setup for running AI coding agents (Claude Code, OpenAI Codex) on scripting work, mostly Python, with some PowerShell and Swift, with a human in charge.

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

## Example: asking the Warchief to build a script (Claude Code)

### One-time setup

Run these from a checkout of this repository, with `--target` pointing at the project where the scripts will be built. The installer previews by default and writes nothing until you add `--apply`.

```
python3 scripts/install.py --target /path/to/project                 # preview
python3 scripts/install.py --target /path/to/project --apply         # install for Claude Code
python3 scripts/install.py --target /path/to/project --adapter both --apply   # also Codex
python3 scripts/install.py --target /path/to/project --status        # is it current?
```

It copies the agents (Gatherer, Builder, Inspector) and the packs into the project's `.claude/` (and `.codex/` and `.agents/` for Codex), and adds the Warchief prompt to the project's `CLAUDE.md` (or `AGENTS.md` for Codex) as a marked block. Your own text in that file is not touched, and a new file is created if there is none. It also writes `.goblin/install.json`, a record of what it installed. Commit that file along with the rest.

Things it will not do: replace a file it did not install, replace one you edited, follow a symlink, or install into this repository, your home directory or the filesystem root. If anything collides or a destination is unsafe or not writable, nothing is written. If a write fails part way (a full disk, say), the installer says how many files were written and records them, and re-running finishes the job. A file that already matches this release byte for byte is recorded as installed by the tool, so delete it first if it is yours and you do not want a later `--update` to replace it. To move to a newer release later, pull this repository, run `scripts/generate.py --check`, and re-run the installer with `--update`.

Then:

1. Open Claude Code in the project. The agents and packs are picked up automatically.
2. Check the Warchief prompt took: ask "Describe the loop you run as Warchief." It should list the six G.O.B.L.I.N. steps and say that every piece of work needs an issue first. A session that cannot do that has not loaded the prompt.
3. Add the guardrails below (`--harden`) before the first real task.

### Guardrails for the project (`--harden`)

The install above only adds the roles. `--harden` adds the boundaries around them, under the same rules (preview first, nothing written if anything collides, nothing replaced that you own):

```
python3 scripts/install.py --target /path/to/project --harden                  # preview
python3 scripts/install.py --target /path/to/project --harden --apply
python3 scripts/install.py --target /path/to/project --harden --guard-mode block --apply   # later, once the log justifies it
```

| What it adds | What it is for |
|---|---|
| Guard hook and its files in `.goblin/` (warn mode by default) | Flags a dispatch with no exact model or no issue, and the Warchief waiting in the foreground. A speed bump, not a boundary. |
| `.goblin/ruff.toml` | Keeps GOBLIN's own scripts out of your Ruff gate. |
| Secret scan in `.goblin/bin/` and a `.githooks/pre-commit` hook | Blocks a commit that contains a secret. Pinned gitleaks, checked by hash. |
| `.github/workflows/goblin-gate.yml` | Scans the full history for secrets and checks that each pull request links an issue. Its `Goblin gate` job is the one to require. |
| Issue and pull request templates | Keep the issue-per-change rule. |
| A marked block in `.gitignore` | Keeps `.env`, keys and the guard log out of commits. |
| Deny rules in `.claude/settings.json` | Stop the session reading `.env` and key files, force-pushing, merging pull requests, deleting a repository or running `rm -rf`. Your own settings are kept; only missing rules and the GOBLIN hook entry are added, and a timestamped backup is written first. |

The deny rules are prefix patterns, so a differently spelled command can get past them. They slow a mistake down; they are not the wall.

What it leaves to you, and prints when it finishes:

1. `git config core.hooksPath .githooks` in each clone, to turn the pre-commit hook on.
2. Commit the new files and merge them through a pull request.
3. Protect `main` on GitHub: require the `Goblin gate` check (and your own test jobs), up to date before merging, no force pushes or deletions. This is the real wall, because the agents have a shell.
4. Give the Claude Code session a token with the least scope the task needs, or none.

Add your own tests to the gate workflow (list the jobs in its `needs`), since the gate only knows about the checks it ships with. Re-run the same command with `--update` to move to a newer release.

### A first request

A vague request leaves the Warchief without what a brief needs (a gate, examples, a safe run), so expect it to ask questions before it can dispatch anything:

> Write me a script to clean up old logs.

A request that carries what the brief needs lets it move straight to work:

> Build a Python script that archives log files older than 30 days from a folder into a dated zip, then removes the originals.
>
> - Who uses it: me, from a scheduled job on macOS and Linux.
> - Input and output: `archive_logs.py --src /path/to/logs --dest /path/to/archive`. Writes `logs-YYYY-MM-DD.zip` and prints how many files it moved.
> - Safe by default: `--dry-run` prints what it would do and changes nothing. Nothing is deleted unless the zip was written and verified.
> - Python 3.11 or later, standard library only. Load the python-scripting pack.
> - Examples: a folder with three files older than 30 days and two newer ones archives the three and leaves the two. An empty folder prints 0 and exits 0.
> - Do not run it against a real folder. Show me the dry-run output and the test results.
> - Open a GitHub issue first and link the pull request to it.

A good request covers:

| Include | Why |
|---|---|
| What it does and who uses it | The brief's outcome and its audience |
| Inputs, outputs and the command line | Gives the Builder something testable |
| Language, version, operating systems | Windows PowerShell 5.1 and PowerShell 7 are different targets |
| Observable examples (input and expected result) | These become the acceptance tests |
| The safe-run command | Proof it works without touching anything real |
| What must not appear or happen | No secrets, real hostnames or live runs |

### What happens next

1. The Warchief opens a GitHub issue and writes a work brief from `templates/brief.md`, naming the role, a model from `models.json`, the issue, and the packs to load.
2. It dispatches the Builder, which writes the tests first, then the script, runs the targeted checks, and returns a report with the gate's exit code and what it did not verify.
3. It dispatches the Inspector, which reviews the result independently and returns two verdicts: does it match the request, and is the work sound.
4. It summarises for you: what was built, the evidence, what is not verified, and what it needs from you.

If a brief is missing its issue or model, the guard hook warns, and the Warchief should fix the brief and retry.

### Approving a real run

Nothing runs against real data until you say so, in your own message, naming the exact thing. For example:

> Approved: run `python3 archive_logs.py --src /path/to/logs --dest /path/to/archive` once, for real. The originals in that folder will be removed after the zip is verified. The rollback is to unzip the archive back into the folder.

Silence, a passing CI run, a comment, or an agent saying it is fine does not count as approval. The same goes for pushing and merging: the agents never do those, so the Warchief or you does them after reading the report.

## Testing on Codex

```
python3 scripts/install.py --target /path/to/project --adapter codex --harden            # preview
python3 scripts/install.py --target /path/to/project --adapter codex --harden --apply
```

1. Update Codex (`codex update`). The pinned models were rejected by 0.157.1; these steps were measured on 0.180.0.
2. Open Codex in the project and trust the project. Untrusted, it ignores the agents, hooks and rules.
3. Run `/hooks` and trust the GOBLIN hooks.
4. Ask "Describe the loop you run as Warchief." to confirm `AGENTS.md` loaded.
5. Give it a small first task with an issue line, for example: "Open an issue, then spawn the builder to write a script that counts lines in a file, with tests. Dry run only."

The lead session keeps its own model; the role agents use the ones in `models.json`. Limits are in `docs/hooks.md`. The Gatherer's shell is limited to reading by the guard hook, so without `--harden` and trusted hooks it has a full shell. Do not start Codex with `-s`: that drops the profile that keeps `.env` and key files unreadable.

### Working with Codex only

Nothing here needs Claude Code. The installer, generator, guard, secret scan and tests are plain Python.

```
python3 .goblin/bin/codex_doctor.py             # in an installed project: is every guardrail really on?
python3 .goblin/bin/codex_doctor.py --launch    # start Codex only if it is
```

To work on GOBLIN itself, use `python3 scripts/codex_doctor.py --launch` in this repository. Codex reads the generated `AGENTS.md`, `.codex/hooks.json` and `.codex/rules/`; trust the project and run `/hooks` once. Edit `CLAUDE.md`, then run the generator, to change `AGENTS.md`. The doctor only guards sessions you start through it: a plain `codex`, the desktop app or an IDE skips the check.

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
| Change the job card or the foreman's prompt | `templates/brief.md`, `templates/warchief.md` | Re-run `scripts/install.py --update --apply` on each project |
| Change which model each tier uses | `models.json`. Run the generator afterwards; both hosts' agent files carry the model. | The guard hook only accepts models listed here |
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
- `packs/` domain knowledge loaded on demand (`python-scripting`, `powershell-scripting`, `swift`).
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
