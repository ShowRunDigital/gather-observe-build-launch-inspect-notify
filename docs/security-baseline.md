# Security baseline

What this repository enforces, what it documents for the owner to apply, and what is not possible yet.

## Enforced in the repository

| Control | Where |
|---|---|
| Private vulnerability reporting, scope, timelines | `SECURITY.md` |
| Secret scan, staged (hook) and full history (CI), pinned gitleaks verified by sha256 | `scripts/secret_scan.py`, `.githooks/pre-commit`, `.github/workflows/security.yml` |
| Actions pinned to a commit with a version comment; read-only workflow permissions; no event text in `run:` | `tests/test_github_files.py` |
| Action updates proposed weekly after a 7-day cooldown | `.github/dependabot.yml` |
| CodeQL and dependency review, only when the repository is public | `.github/workflows/security.yml` |
| Secret and key file patterns ignored | `.gitignore` |
| Role tool lists and the least-privilege table | `roles/`, `policies/agent-sandbox.md` |
| Dispatch and wait checks | `scripts/goblin_guard.py` (warn mode, see `docs/hooks.md`) |

Enable the hook once per checkout: `git config core.hooksPath .githooks`. Offline, the hook warns and allows the commit; CI still scans.

## Applied on GitHub (settings, not files)

The repository is public. These settings live on GitHub, not in the repository, so a fork or a fresh copy does not inherit them. The owner approved each one in their own message; an agent applied them with the API and read each back.

| Setting | Value |
|---|---|
| Visibility | public |
| Secret scanning and push protection | on |
| Dependabot alerts (turns on the dependency graph) | on; `dependency review` in `security.yml` fails with a 403 without the graph |
| `main`: required check | `CI green`, up to date before merging (strict) |
| `main`: conversation resolution | required |
| `main`: force push and deletion | off |
| `main`: administrators | not enforced, so the owner can merge their own pull requests |
| `main`: required reviews | none while there is one contributor |

Every change to `main` goes through a pull request. Drift is not audited: re-read the rule with `gh api repos/OWNER/REPO/branches/main/protection` after changing the plan, the repository or the check names. The `CI green` name must match the job name in `ci.yml`.

## Still open

- Require code-owner review once there is a second contributor (CODEOWNERS is not written yet, see the issue tracking it).
- CodeQL and dependency review run only on a public repository. If the repository goes private again, they skip and branch protection and secret scanning may stop being available.
- A guard hook that blocks, and a sandbox that enforces the role table, are not built; both remain doctrine.
