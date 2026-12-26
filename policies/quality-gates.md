# Quality gates

- A plan or a reviewer's opinion is not proof of execution. Run the targeted checks that cover your change (the command in the brief, else the tests and lint for the files you touched) and capture the exit code. POSIX shell: `<checks> > "$SCRATCH/gate.log" 2>&1; echo "gate exit=$?"`. PowerShell: `<checks> *> "$env:SCRATCH/gate.log"; "gate exit=$LASTEXITCODE"`. CI runs the full gate and CI is the judge, so do not run the full local suite unless the brief names it. Never pipe a gate into `grep`, `tail` or `Select-String` and chain on the result.
- **If no gate is defined** (neither the brief nor the repository documents one), the gate is `not-run - none defined`. Run the test and lint commands you can find for the files you touched, list them under OTHER GATES, and propose a gate command in the report. Never invent a command and call it the gate.
- Typical gates: Python `python -m unittest` or `pytest`, plus `ruff check` and `ruff format --check`; PowerShell `Invoke-Pester` and `Invoke-ScriptAnalyzer`; Swift `swift build`, `swift test` and `swift format lint --strict`.
- Report every applicable gate (tests, lint, build, security scan, docs) with exactly one of four statuses: **pass**, **fail**, **not-run**, **n-a**. Each carries the command and a reason. A failure is never hidden as n-a; if a gate could not run, it is not-run.
- **Never weaken a check to get green** (opt-outs, skips, narrower scopes, loosened tests). If that is the only route, stop and escalate with the evidence.
- **Inspectors prove fixes bite.** For every claimed fix and every new test, revert the fix in a scratch copy, confirm the test goes red, restore, confirm green. A test that stays green on revert is a finding.
- **Inspectors finish with a clean tree.** After any revert or mutation, restore the exact bytes and show the proof (empty `git status --porcelain`, or a diff against head).
- Guard tests collect loosely, assert strictly (including that something was collected) and include a negative case proving the guard bites.
- Every report starts with the shared header (role, model, issue, head, base, gate, other gates, packs loaded, tree, not verified) so the Warchief can log it without re-reading the report.
- Say what you did not run (NOT VERIFIED). Never write "plausible" for something you could have run.
