# The guard hook

`scripts/goblin_guard.py` is a Claude Code `PreToolUse` hook. It checks two things the prompts can only ask for:

| Rule | Checks | Applies to |
|---|---|---|
| `no-model`, `inherit-model`, `unapproved-model` | A dispatch names an exact model from `models.json` (or the `sonnet`/`haiku` aliases), or uses a role agent that pins one. `inherit`, `opus`, `fable` and unknown ids are flagged. | `Agent`, `Task` |
| `no-issue`, `issue-placeholder` | The brief has its own line `issue: owner/repo#N`, N at least 1, not the template placeholder. | `Agent`, `Task` |
| `lead-wait` | The Warchief does not run `gh run watch`, `gh pr checks --watch`, `sleep` of 10 seconds or more, or a `sleep` polling loop in the foreground. Use `run_in_background` or a monitor agent. | `Bash`, lead only |

The issue check is format only. It never asks GitHub whether the issue exists.

## Install

```
python3 scripts/install_hooks.py            # preview, writes nothing
python3 scripts/install_hooks.py --apply    # install in warn mode into .claude/settings.json
python3 scripts/install_hooks.py --status
python3 scripts/install_hooks.py --mode block --apply
python3 scripts/install_hooks.py --uninstall --apply
```

The installer changes only its own entry, keeps every other hook and setting, writes a timestamped backup before it changes a file, and refuses to touch a settings file that is not valid JSON. On Windows use `python` (or `py`) in place of `python3`; the installed command tries `python3` and falls back to `python`.

In another project, `python3 scripts/install.py --target /path/to/project --harden --apply` installs the hook under `.goblin/` with the secret scan, the gate workflow and the permission rules. See the README's "Guardrails for the project".

## Warn first, then block

In **warn** mode (the default) every call is allowed. A broken brief or a foreground wait produces a visible message and a note the model sees, so it can correct itself. In **block** mode the call is denied with the reason.

Each checked call adds one line to `.goblin-state/guard-log.jsonl` (git-ignored): time, tool, role name, rules hit, decision. It never holds prompt or command text. Read it with:

```
python3 scripts/goblin_guard.py --summary
```

Flip to block only after the log shows the warnings are real and not noise. Then `install_hooks.py --mode block --apply`.

## Codex

```
python3 scripts/install_hooks.py --host codex            # preview .codex/hooks.json
python3 scripts/install_hooks.py --host codex --apply
```

Then open Codex in the project, trust the project, and run `/hooks` to trust the GOBLIN hooks. Until both are done Codex skips them without an error. A changed hook (a new mode, say) has to be trusted again.

What differs from Claude Code, measured on codex-cli 0.180.0 on macOS:

| Topic | On Codex |
|---|---|
| Dispatch check | The spawn tool is `collaborationspawn_agent`. The matcher must cover the whole name; `Agent` and `spawn_agent` did not match it. |
| Model rules | The role agent file's model, else the spawn call's `model`. Neither gives `no-model`. |
| Issue rules | The brief reaches the hook encrypted, so `no-issue` checks the spawn's `task_name`, which must start `issue<N>_` for a role agent. `report-no-issue` checks the report's `ISSUE:` line afterwards; block mode sends it back once. |
| Secret reads | `secret-read` denies a reading command, or an MCP call, that names a secret file, for every agent and in warn mode too. It still applies when `-s` drops the sandbox profile. It matches text, so a disguised name gets past it. |
| Force push | `force-push` denies `git push` with `--force`, `-f`, `--mirror` or a `+` refspec anywhere on the line, in warn mode too. The command rules only match the start of a command. It matches text, so branch protection is still what stops a force push. |
| Approvals | `secret-approval` denies a request to run, outside the sandbox, a command that names a secret file. Codex also tells the model not to ask for this when a profile denies the read, so the hook is a backstop and has not fired in a live run. It matches command text only. |
| `lead-wait` | Same patterns. Sub-agent commands carry `agent_id` and are skipped. |
| Block mode | A denied shell command or spawn does not run. A role report with no `ISSUE:` line is sent back once. |
| Role tool lists | `role-tool` and `role-spawn` hold a role sub-agent to its `tools:` line: no MCP tools or spawning for any role, no patches for the Gatherer or Inspector. They deny in warn mode too. |
| Gatherer shell | Codex reads files through the shell, so the Gatherer keeps it and `read-only-shell` allows one plain command: `cat`, `grep`, `head`, `ls`, `nl`, `pwd`, `rg`, `tail`, `wc` or `sed -n 1,80p FILE`. Pipes, redirects, variables and obvious secret files are refused, in warn mode too. It filters command text and is not a sandbox. Without trusted hooks (or without `--harden`) the Gatherer has a full shell. |

`--harden` also installs `.codex/rules/goblin.rules`, which refuses force pushes, pull request merges, repository deletion, `gh secret`, `gh auth token` and `rm -rf`. It also installs `.codex/config.toml`: a permission profile that makes the OS sandbox refuse `.env`, key files, `~/.ssh` and `~/.aws` to every sandboxed command, keeps `.goblin/` and `.githooks/` read-only, and turns live web search on. Codex ignores the profile if `sandbox_mode` is set or `-s` is passed, and it does not cover MCP tools or a command you approve to run outside the sandbox. An existing `.codex/config.toml` keeps its text, with GOBLIN's settings added in marked sections; if it already sets `sandbox_mode`, `default_permissions` or a `goblin` profile, the install stops without writing. The rules are prefix matches, and Codex does not split a script that uses redirection, variables or wildcards, so they are easy to get past.

The role limits cannot see hosted tools such as web search, or edits made by a shell command. Like every hook they apply only once trusted.

Not measured: Windows (the `commandWindows` form is tested only through Python), and the Codex desktop app and IDE.

## Limits

- A speed bump, not a security boundary. A brief is model-written text, so a line in it can be written by a model that a prompt injection has talked into it.
- The wait rule is a pattern match on the command text, at command position. It misses a wait hidden inside `bash -c "..."` or a script file, and it can flag a legitimate foreground wait; add `# lead-wait: ok - <reason>` (at least 12 characters) when one is intended.
- The guard is meant to skip Bash calls made by subagents so a monitor agent may watch. That relies on the hook event carrying `agent_id` or `agent_type`. UNVERIFIED against a live Claude Code session: until it is, expect the rule to also flag subagent waits.
- The output format (`systemMessage`, `additionalContext`, `permissionDecision`) follows the SAFO guard's working output. UNVERIFIED in this repository: no live session has run this hook yet.
- On any error the hook fails open: the call is allowed and a warning says no check ran.
- Not covered: pushes and merges (the role files and the Warchief prompt forbid them; nothing enforces it), and live-run approval.
