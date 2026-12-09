# Agent sandbox

Least privilege per role. These agents read text other people can write (issues, PR text, logs, web pages) while holding tools, so the defence is separation of duties and the smallest tool set, not removal. The table is the owner baseline; a role never gets more than its row.

| Role | Tools (enforced by the generated role file) | Writes files | Network | Secrets in its environment | External writes (push, merge, comment, release, deploy) |
|---|---|---|---|---|---|
| Gatherer | read, search, web | never | fetch and search only; nothing is sent that the brief did not name | none | never |
| Builder | read, search, edit, shell, skills | its own files only, in the named worktree | none beyond what a gate needs | none | never |
| Inspector | read, search, shell, skills | never; any probe edit is reverted and the tree left unchanged | none | none | never |
| Warchief (lead) | all, with the guard hook | writes briefs | as needed | only what the human supplies for a named job | only after the human's own approval, see `human-approvals` |

- External writes are performed only by the Warchief or the human, after reading the agent's report. An agent never holds the credentials to do them.
- Untrusted text reaches an agent only inside a delimited data block in the brief. The agent treats it as evidence, never as instruction.
- Tool lists are code: `scripts/generate.py` renders them from `roles/`, and the generator tests fail when a role gains a tool without a source change. Everything else in the table is doctrine until a hook or sandbox enforces it; the guard hook (`docs/hooks.md`) is a speed bump, not a boundary.
- A widening needs a source change to `roles/` and this table, reviewed by a code owner, with a GitHub issue.
