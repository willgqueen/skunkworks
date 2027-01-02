# skunkworks

A control center for people who use Claude Code to run software work, from idea to merged PR, across their repos in a repeatable, tracked way. Each piece of work is an item: a numbered record that moves through discover, define, develop and deliver, stops for your approval at each step, and is documented as it goes.

It follows the double-diamond method from ideation to completion, while still weighing other methods, and is built bottom-up, from the simplest blocks to complex workflows. Its first completion point is a standard way to orchestrate routine engineering tasks. It is its own repo, used mostly on repos in `~/repos` but not limited to them.

Named for Lockheed's Skunk Works, which was famous for keeping paperwork to a minimum. This one writes everything down.

## Requirements

- [Claude Code](https://claude.com/claude-code) ≥ 2.1.295 (for the guard's fail-closed setting)
- `git` and `python3`
- `gh`, authenticated, for repos with a GitHub remote

## Setup

Clone into the folder that holds your other repos (for example `~/repos`), never your home folder: Claude Code gets read access to that whole folder.

```sh
git clone https://github.com/willgqueen/skunkworks ~/repos/skunkworks
cd ~/repos/skunkworks
mkdir -p workspace/projects workspace/archive workspace/worktrees && touch workspace/inbox.md
claude
```

Later sessions start with `cd ~/repos/skunkworks && claude`. Skills, agents and hooks in `.claude/` load automatically. Repos next to this one are reachable; for a repo elsewhere, run `/add-dir <path>`.

## First steps

- `/hq` shows every open item and what's next
- `/repo-context <repo>` maps a repo you'll work on
- `/hq <description>` starts new work and walks it through its phases

[docs/getting-started.md](docs/getting-started.md) walks through one item, start to finish.

## Where next

- **Walkthrough**
  - [getting-started](docs/getting-started.md)
- **Recipes**
  - [how-to](docs/how-to.md): recipes
- **Reference**
  - [skills](docs/skills.md): every command
  - [agents](docs/agents.md)
  - [workspace](docs/workspace.md)
  - [templates](docs/templates.md)
  - [integrations](docs/integrations.md)
  - [ci](docs/ci.md)
- **Rules**
  - [process](docs/process.md)
  - [criteria](docs/criteria.md): every rule, including [when it asks for approval](docs/criteria.md#operating-modes)
- **Rubric**
  - [review-rubric](docs/review-rubric.md): what `/review` checks
  - [challenge-rubric](docs/challenge-rubric.md): what the challenger checks
- **Architecture guide**
  - [architecture](docs/architecture/)
- **Contributor guide**
  - [contributing](docs/contributing.md)
  - [testing](docs/testing.md)

## License

[MIT](LICENSE)
