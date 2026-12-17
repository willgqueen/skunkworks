# Templates

Files that skills copy when they create something. Placeholders look like `{{title}}`, and comments (`<!-- … -->`) explain what goes in each section. Skills replace placeholders and fill sections; they don't change a template's structure. To change the structure, edit the template; see [contributing.md](contributing.md).

## Workspace templates

In [`templates/workspace/`](../templates/workspace/). These end up in the gitignored [workspace](workspace.md).

| Template | Becomes | Created by | Holds |
|---|---|---|---|
| [handoff.md](../templates/workspace/handoff.md) | `handoff.md` | hq, deliver | Date, done this session, next actions, standing instructions, authorized actions not yet taken, decisions pending with the user |
| [project.md](../templates/workspace/project.md) | `projects/<project>/project.md` | repo-context, new-item | What the project is, repos, stack, commands, layout, [mode](criteria.md#operating-modes) (`supervised`, `Autonomy allowed: no`), conventions learned |
| [grant.md](../templates/workspace/grant.md) | `grants/<date>-<slug>.md` | hq | A [grant](criteria.md#operating-modes): the user's words, start, projects, whether it waives gates, run log, end |
| [overview.md](../templates/workspace/architecture/overview.md) | `projects/<project>/architecture/overview.md` | repo-context (creates; refreshes What it is), develop (creates if missing; matches approved designs), architect (creates if missing; updates for standalone decisions) | What the system is, C4 context and container diagrams, top quality attributes |
| [decisions.md](../templates/workspace/architecture/decisions.md) | `projects/<project>/architecture/decisions.md` | repo-context, develop or architect (creates), develop (sets each item's rows), architect (adds standalone decisions' rows) | One row per significant decision: date, decision, choice, item |
| [decision.md](../templates/workspace/architecture/decision.md) | `projects/<project>/architecture/decisions/<date>-<slug>.md` | architect | A standalone decision in MADR sections: In plain terms, context, drivers, options, outcome, consequences, confirmation, pros and cons, more information |
| [item.md](../templates/workspace/item.md) | `items/<NNN>-<slug>/item.md` | new-item | Frontmatter (kind, status, phase, size, risk, parent, repos, dates), Intent, Log |
| [discover.md](../templates/workspace/discover.md) | the item's `discover.md` | new-item, discover | Problem, In plain terms, Context, Options seen, Open questions, Challenge and Auto-decided (gate policy `auto`) |
| [define.md](../templates/workspace/define.md) | the item's `define.md` | new-item, define | Goal, In plain terms, scope, acceptance criteria, assumptions, approach (M), Challenge and Auto-decided (gate policy `auto`) |
| [develop.md](../templates/workspace/develop.md) | the item's `develop.md` | develop, architect (its decision entries) | In plain terms, approach, decisions, tasks with the ACs they serve, risks, Challenge and Auto-decided (gate policy `auto`) |
| [deliver.md](../templates/workspace/deliver.md) | the item's `deliver.md` | new-item (S items), deliver | Plan, tasks, progress, verification per AC, review, CI, outcome |

new-item creates only the starting phase's doc. Later phase skills create theirs when they run.

## CI templates

[`ci/templates/`](../ci/templates/) holds the caller workflow and Renovate config that `/ci` copies into target repos ([docs/ci.md](ci.md)). The caller's placeholders are `STACK`, `OWNER`, `SHA`, `VERSION` and `DEFAULT_BRANCH`.

## Repo templates

In [`templates/repo/`](../templates/repo/). These shape what goes **into target repos**. A repo's own conventions (CLAUDE.md, CONTRIBUTING, commitlint config, `.github/pull_request_template.md`) always override them. Both are checked against [sensitive content](criteria.md#building-blocks) before use.

| Template | Used for | Used by |
|---|---|---|
| [commit.md](../templates/repo/commit.md) | Commit messages: `<type>(<scope>): <summary>`, a body saying why, the attribution trailer | deliver |
| [pull-request.md](../templates/repo/pull-request.md) | PR descriptions: Summary, Changes, Verification, Notes, Auto-decided (gate policy `auto`) | deliver |
