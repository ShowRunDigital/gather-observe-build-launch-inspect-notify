# Issues and the Project board

The rule is **no hidden work**: every task has an issue and a board card before work starts, and every pull request links its issue. The files in `.github/` enforce what they can:

- `ISSUE_TEMPLATE/task.yml` and `bug.yml`: issue forms. Blank issues are off.
- `pull_request_template.md`: starts the description with `Refs #`.
- `workflows/ci.yml`: lint, adapter drift check and tests on Linux and Windows (required), the same on macOS in a separate job that reports but is not required because macOS runners are scarce, a check that the pull request links an issue, and one gate job named **CI green**.
- `workflows/project-board.yml`: adds each new issue and pull request to the board. It does nothing until you finish the setup below.

## One-time setup

These steps create things on GitHub. Run them yourself, or ask the assistant to run them one at a time. Replace `OWNER` with your GitHub account name and `REPO` with the repository name.

1. **Give the CLI the project scope** (a browser step only you can do):

   ```
   gh auth refresh -s project
   ```

2. **Create the board.** `@me` means your own account.

   ```
   gh project create --owner "@me" --title "GOBLIN"
   gh project list --owner "@me"
   ```

   Note the project number `N` from the list.

3. **Link it to the repository and add a Step field** (the GOBLIN stage a card is in):

   ```
   gh project link N --owner "@me" --repo OWNER/REPO
   gh project field-create N --owner "@me" --name "Step" --data-type SINGLE_SELECT \
     --single-select-options "Gather,Observe,Build,Launch,Inspect,Notify"
   ```

   The default Status field (Todo, In Progress, Done) already exists. In the board's web settings, add a Board view grouped by Status and a Table view grouped by Step.

4. **Create the `task` label** the issue form uses (`bug` already exists):

   ```
   gh label create task --repo OWNER/REPO --color 0E8A16 --description "A unit of work for the Warchief to brief"
   ```

5. **Let the workflow write to the board.** The built-in workflow token cannot edit a user-owned Project, so the workflow needs a token of yours:
   - Create a personal access token (classic; at the time of writing, fine-grained tokens could not reach user-owned Projects, which is UNVERIFIED and worth rechecking in GitHub's documentation). On a **public** repository the `project` scope is enough. On a **private** repository the action also needs `repo`, because it must read the issue; without it the run fails with "Could not resolve to a node with the global id". If you do not want a long-lived `repo` token, use the board's built-in "Auto-add to project" workflow instead and delete `project-board.yml`.
   - Store it as a repository secret and give the workflow the board address. `gh secret set` asks you to paste the token, so it never appears in a command line or shell history:

   ```
   gh secret set PROJECT_TOKEN --repo OWNER/REPO
   gh variable set PROJECT_URL --repo OWNER/REPO --body "https://github.com/users/OWNER/projects/N"
   ```

6. **Protect `main`** (recommended): see `docs/security-baseline.md` for the rule that is applied. It needs a public repository or a paid plan.

## Check it works

Open an issue from the Task form. Within a minute the workflow run `Project board` should succeed and a card should appear on the board. Open a pull request with no `Refs #` line and confirm `pull request links an issue` fails.

## Limits

- Nothing here has run on GitHub yet. The workflows are written and unit-tested for shape, not exercised.
- The board is not audited: a card can still be missing, or in the wrong column, until someone looks. A scheduled audit like SAFO's `audit` and `reconcile` is not built.
- The Action runs `pull_request` events, which do not receive secrets from forks. That is fine for a private repository you control; for outside contributors, decide how cards get added.
