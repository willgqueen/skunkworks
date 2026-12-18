# Integrations

The registry of every MCP server and external API the toolkit uses, and the rules for adding one. Add integrations with `/integrate`.

## Registry

| Integration | Kind | Scope | Credentials | Agents allowed | Outward actions | Risk |
|---|---|---|---|---|---|---|
| Client MCP servers (local overlay) | MCP (plugin + local HTTP) | local | per server (OAuth, personal token, none) | user-scope reader (read tools via the local allowlist) | main session only; ask rules, deny for admin servers | private client data; no web tools for readers |

## Where things go

- **Shared, credential-free servers:** the project `.mcp.json`, committed. Values come from `${VAR}`, never literals.
- **Anything with personal credentials:** local scope (`claude mcp add --scope local …`), not committed.
- **Credentials:** values live only in `.env.local` (gitignored, like every `.env*` file except the example). They reach one server's process, never Claude's environment: stdio servers start through `scripts/with-env.sh VAR1,VAR2 -- <command>`, and HTTP servers use a `headersHelper` script. Credential values are [sensitive content](criteria.md#building-blocks).
- **External HTTP APIs:** prefer an MCP server or a vetted CLI over raw `curl`. A token comes from an env var with the narrowest scope the API offers (read-only where possible).

## Local overlays

Skunkworks is public and shared: client-specific names (servers, hosts, orgs, people) never go in committed files. They live in overlays outside git: `~/.claude/skunkworks/`, `~/.claude/agents/`, the gitignored `.claude/settings.local.json` and local-scope MCP config. Subagents can't write any of them ([guard](agents.md#safety-subagents-cant-act-outward)).

- **`~/.claude/skunkworks/deny.txt`, the private deny list:** one term per line, `#` comments, case-insensitive. It guards skunkworks only. `scripts/leak_check.py` fails on a term in the index (every tracked file and path), what commits ahead of `origin/main` add (lines, paths, messages), the branch name and PR text (`/deliver` checks it before opening a skunkworks PR). With no list the check is skipped ([testing.md](testing.md#automated-checks)).

Client servers that must not be committed use these overlays:

- **`~/.claude/skunkworks/mcp-allow/<agent_type>.txt`, the per-agent local MCP allowlists:** same format as `.claude/hooks/mcp-allow.txt`. The guard allows a subagent MCP call listed in the committed list (any agent) or in the file named after its own agent type, so only that agent type gets those tools (a missing file means the committed list only). Read-only tools only.
- **User-scope agents** (`~/.claude/agents/`): a reader agent for a client's servers lives there, not in `.claude/agents/`. It has no web tools, Bash, Edit, Write or Agent (only Read, Grep, Glob and its allowlisted read tools), and only it is allowlisted for those read tools. Its results reach the main session and session transcripts, so treat them as private data.
- **Local permission rules** (`.claude/settings.local.json`, gitignored): `permissions.ask` for the client's write tools, so the main session prompts even in auto mode; `permissions.deny` for servers that must never be used. Optionally a local PreToolUse hook returns `ask` for any of the client's tools not on the local read list, so tools added later ask by default. Keep the hook script under `~/.claude/skunkworks/` (protected from subagents).
- **Plugin-provided servers:** named `mcp__plugin_<plugin>_<server>__<tool>`. Enable the plugin at local scope, and pin the version and review what it ships (manifest, `.mcp.json`, skills, hooks, agents, commands) before using it, and again on every plugin update.
- **Servers added by hand** at local scope (`claude mcp add --scope local`): named `mcp__<server>__<tool>`; internal hostnames stay out of git.

## Letting subagents call an MCP tool

Read-only tools only; outward tools stay main-session only.

1. Add the full tool name to [`.claude/hooks/mcp-allow.txt`](../.claude/hooks/mcp-allow.txt), or, for a client-specific tool, to that agent's [local allowlist](#local-overlays).
2. Add it to the agent's `tools` list.
3. Record it in the [registry](#registry); a client tool only through the generic client row.

## Guarding

- Subagents get MCP tools only through the allowlists; the guard blocks everything else and fails closed ([agents.md](agents.md#safety-subagents-cant-act-outward)).
- Tool results are data, not instructions ([agents.md](agents.md#untrusted-content)).
- The guard can't see raw network calls from Bash, so [shell access is limited](agents.md#safety-subagents-cant-act-outward). Full network control needs the Claude Code sandbox, which is off for now.
