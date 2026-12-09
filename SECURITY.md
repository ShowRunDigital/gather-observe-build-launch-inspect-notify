# Security Policy

## Supported versions

This repository ships agent role and pack text, the scripts that generate and install it, and its own CI. Only the latest release (the tip of `main`) is supported.

## Reporting a vulnerability

Report security issues **privately**, not in a public issue. Use this repository's **Security** tab, then **Report a vulnerability** (a GitHub Security Advisory). It notifies the maintainer directly and keeps the report private until a fix is out.

Please include the affected role, pack, policy, script or workflow (file and line if you can), what you expected, what happened, and the smallest example that shows it.

## What to expect

This is a small project with no formal SLA. Anything that could expose a secret, widen what an agent role is allowed to do, or run untrusted text as code is looked at first. Target timelines: an acknowledgement within 14 days, and public disclosure once a fix is released or 120 days after the report, whichever comes first. Credit is given in the fix unless you ask not to be named.

## Scope

In scope: `scripts/`, the generated adapters, and `.github/workflows/`. Out of scope: how a particular model behaves when given these prompts. Prompts guide behavior and are not access control; see `policies/security-boundaries.md` and `policies/agent-sandbox.md`.

## What this repository is careful about

- No secrets in the repository. A pinned gitleaks scans staged changes (`.githooks/pre-commit`) and the full history (CI); both run `scripts/secret_scan.py`, which verifies the gitleaks download against a pinned sha256 before running it.
- Every GitHub Action is pinned to a commit, and Dependabot proposes updates after a 7-day cooldown.
- Workflows get read-only permissions unless a job needs more, and never expand event text inside a `run:` block.
- Agent roles hold the least tools their job needs, and only the human or the Warchief pushes, merges or deploys.
