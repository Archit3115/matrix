# GitHub setup

How the repository is configured. There is **no hosted CI**: the repository has no GitHub Actions workflows, so
nothing runs on GitHub's side. Changes are checked locally with `python tests/ci_local.py` (see
[CONTRIBUTING.md](../CONTRIBUTING.md#checks-before-merging)) and reach `main` only through a pull request.

```mermaid
flowchart LR
  branch["Branch or fork"] --> local["python tests/ci_local.py<br/>passes locally"]
  local --> pr["Pull request<br/>to main"]
  pr --> threads{"Review threads<br/>resolved?"}
  threads -->|"no"| fix["Push a fix"]
  fix --> local
  threads -->|"yes"| merge["Squash or rebase merge<br/>to main"]
  merge --> cleanup["Head branch deleted"]
```

## Branch ruleset

The ruleset is stored in [`.github/rulesets/main-protection.json`](../.github/rulesets/main-protection.json) and is
live on the repository as **matrix-protect**. To recreate it: **Settings → Rules → Rulesets → New ruleset → Import
a ruleset**, choose that file, and check that **Enforcement status** is **Active**.

What it enforces on the default branch (`~DEFAULT_BRANCH`, that is `main`), with no bypass for anyone:

| Rule | Effect |
|---|---|
| Restrict deletions | `main` cannot be deleted. |
| Block force pushes | No history rewrites on `main`. |
| Require linear history | No merge commits on `main`. |
| Require signed commits | Commits on `main` must be signed. Merges made on GitHub are signed by GitHub. |
| Require a pull request before merging | Every change arrives through a PR; squash or rebase merge. |
| ↳ 0 required approvals | A sole maintainer can merge their own PRs. Raise this when there are other reviewers. |
| ↳ Require conversation resolution | Every review thread must be resolved. |

There are no required status checks, because nothing on GitHub produces them.

## Security features

**Settings → Advanced Security** (named **Code security** on some accounts). None of these need Actions:

| Setting | Why |
|---|---|
| **Private vulnerability reporting: Enable** | [SECURITY.md](../SECURITY.md) points reporters to Security → Report a vulnerability. |
| **Secret scanning: Enable** | Flags committed tokens and keys. |
| **Push protection: Enable** | Blocks pushes that contain a recognised secret. |

`.env` files and `*.pem` keys are also in `.gitignore`, so they are never committed by accident.

## Pull request and merge settings

**Settings → General → Pull Requests:** clear **Allow merge commits**, keep **Allow squash merging** and **Allow
rebase merging**, and select **Automatically delete head branches**.

## Turning hosted CI back on

The workflows were removed while the account could not run Actions. They are in the history: `git show
afa158e:.github/workflows/ci.yml` (and `codeql.yml`, and `.github/dependabot.yml`). To restore them, bring those files
back in a PR, let them run once, then add a **Require status checks to pass** rule for `ci-ok` to the ruleset.
