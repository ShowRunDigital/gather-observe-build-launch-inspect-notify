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

## Owner actions (not done by an agent)

Target for the default branch, taken from the SAFO standard:

- Require the `CI green` check, up to date before merging (strict), conversation resolution on.
- No force push, no deletion.
- Require code-owner review once there is a second contributor.
- Secret scanning and push protection on once the repository is public.

**Not possible today:** this repository is private on a plan without branch protection, secret scanning or code scanning (the API returns "Upgrade to GitHub Pro or make this repository public"). Until it is public or the plan changes, the gates above are a target and CI is the only check. Re-run the check after changing the plan or visibility.
