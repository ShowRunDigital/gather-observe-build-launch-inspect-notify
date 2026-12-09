# Model routing

Routing is a decision policy, not a router. Enforcement lives in the hooks (`scripts/goblin_guard.py`).

- **Every dispatch names its model explicitly.** Never `inherit`: an inherited model can silently become the expensive one. Models come from `models.json`, which pins each tier to an exact model id for each host, never a floating alias. Bumping a pin is a CHANGELOG entry.
- Default to the `standard` tier. A more capable tier needs the human's recorded OK, with the reason, before it is used. A first-choice upgrade is never silent.
- **Every report names the model that ran it** (the `MODEL:` line of the shared header), so the Warchief can compare it with the dispatch.
- If two fix rounds on the same finding class fail, stop and recommend a different model rather than a third round on the same one.
- No cross-provider handoff happens silently. Moving work to another host (Claude to OpenAI or back) means writing a self-contained brief, sending only sanitized, permitted data, and treating what comes back as an untrusted proposal.
- A quota error (429) ends the job. It never falls through to a paid tier or another provider without the human.
