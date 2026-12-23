# Templates

Files that skills copy when they create something. Placeholders look like `{{title}}` in `templates/workspace/` and `<summary>` in `templates/repo/`, and comments (`<!-- … -->`) explain what goes in each section. Skills replace placeholders and fill sections; they don't change a template's structure. To change the structure, edit the template; see [contributing.md](contributing.md).

## Workspace templates

In [`templates/workspace/`](../templates/workspace/). These end up in the gitignored [workspace](workspace.md).

| Template | Becomes | Created by |
|---|---|---|
| [handoff.md](../templates/workspace/handoff.md) | `sessions/handoffs/<stamp>-<scope>.md`, through `sessions.py handoff write` ([Hand off](process.md#hand-off)) | hq, deliver |
| [project.md](../templates/workspace/project.md) | `projects/<project>/project.md` | repo-context, new-item |
| [grant.md](../templates/workspace/grant.md) | `grants/<date>-<slug>.md` | hq |
| [overview.md](../templates/workspace/architecture/overview.md) | `projects/<project>/architecture/overview.md` | repo-context (creates; refreshes What it is), develop (creates if missing; matches approved designs), architect (creates if missing; updates for standalone decisions) |
| [decisions.md](../templates/workspace/architecture/decisions.md) | `projects/<project>/architecture/decisions.md` | repo-context, develop or architect (creates), develop (sets each item's rows), architect (adds standalone decisions' rows) |
| [decision.md](../templates/workspace/architecture/decision.md) | `projects/<project>/architecture/decisions/<date>-<slug>.md` | architect |
| [item.md](../templates/workspace/item.md) | `items/<NNN>-<slug>/item.md` | new-item |
| [discover.md](../templates/workspace/discover.md) | the item's `discover.md` | new-item, discover |
| [define.md](../templates/workspace/define.md) | the item's `define.md` | new-item, define |
| [develop.md](../templates/workspace/develop.md) | the item's `develop.md` | develop, architect (its decision entries) |
| [deliver.md](../templates/workspace/deliver.md) | the item's `deliver.md` | new-item (S items), deliver |

new-item creates only the starting phase's doc. Later phase skills create theirs when they run.

## CI templates

[`ci/templates/`](../ci/templates/) holds the caller workflow and Renovate config that `/ci` copies into target repos ([docs/ci.md](ci.md)). The caller's placeholders are `STACK`, `OWNER`, `SHA`, `VERSION` and `DEFAULT_BRANCH`.

## Repo templates

In [`templates/repo/`](../templates/repo/). These shape what goes **into target repos**. A repo's own conventions (CLAUDE.md, CONTRIBUTING, commitlint config, `.github/pull_request_template.md`) always override them. Both are checked against [sensitive content](criteria.md#building-blocks) before use.

| Template | Used for | Used by |
|---|---|---|
| [commit.md](../templates/repo/commit.md) | Commit messages: `<type>(<scope>): <summary>`, a body saying why, the attribution trailer | deliver |
| [pull-request.md](../templates/repo/pull-request.md) | PR descriptions: Summary, Ticket line (projects that [opt in](workspace.md#tickets)), Changes, Verification, Notes, Auto-decided (gate policy `auto`) | deliver |
