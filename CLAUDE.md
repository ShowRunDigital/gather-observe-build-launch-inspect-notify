# Working in this repository

- `roles/`, `packs/`, `policies/`, `fragments/` and `templates/` are the sources. Files under `.claude/`, `.agents/` and `AGENTS.md` are generated from them once the generator exists. Never edit a generated file; edit the source and regenerate.
- A rule several roles share lives in `fragments/` and is spliced in with a `{{fragment:NAME}}` line. Edit the fragment, not the copies.
- Python scripts are standard library only (3.11+), and must run on macOS, Linux and Windows. Tests may use `pyyaml`.
- Keep real hostnames, addresses, usernames, home paths and employer names out of every file. Use placeholders (`host.example`, `192.0.2.10`, `/path/to`).
- Every change has a GitHub issue; every PR links it.
