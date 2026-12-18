---
name: new-item
description: Create a new work item (initiative, feature, task or investigation) in the workspace, choose its kind and size, and set up its starting phase doc. Use when the user describes new work to do, a bug, an idea to pursue, a question to investigate, or asks to triage something from the inbox.
argument-hint: <project> <description of the work>
---

# new-item

Turn a description of work into a numbered item under `workspace/projects/<project>/items/`, following [docs/workspace.md](../../../docs/workspace.md) and [docs/process.md](../../../docs/process.md). This skill only sets up the item. It does not start phase work.

## 1. Resolve the project

- Use the project the user names. If none is named, infer it from the conversation; if that's ambiguous, list the projects in `workspace/projects/` and ask.
- If the project doesn't exist yet:
  - If a matching repo exists (`../<project>`, next to this repo, or a path the user gave), run the **repo-context** skill first.
  - If it's an idea with no repo yet, create `workspace/projects/<project>/items/` and a `project.md` from the template, with *Repos* set to "none yet".
- Read `project.md` before going on.

## 2. Classify

Apply the rules in [docs/criteria.md](../../../docs/criteria.md) exactly. Don't restate or loosen them here.

- **Kind:** [criteria.md#kind](../../../docs/criteria.md#kind). For an initiative, the split skill proposes and creates its children.
- **Size:** [criteria.md#size](../../../docs/criteria.md#size). Check the L conditions first, then S. In the report, name the condition that decided the size. If the description is [too thin to size](../../../docs/criteria.md#size), ask one question.

Then run the **split** skill on the description. If you choose to split, create what it proposes instead of one item.

**Starting phase**

| Item | Starts in |
|---|---|
| S | deliver |
| M | define |
| L, investigation | discover |

## 3. Create

1. **Title:** short and imperative ("Add retry to webhook sender").
2. **Slug:** taken from the title, per the [slug rule](../../../docs/workspace.md#layout).
3. **Reserve the ID:** run `python3 -I scripts/reserve_id.py <project> <slug>`. It picks the next `NNN`, creates `items/<NNN>-<slug>/` and prints `<NNN> <path>`. On a non-zero exit, fix the slug or project and rerun.
4. In the folder it printed, create:
   - `item.md` from [the template](../../../templates/workspace/item.md). Fill all fields. Use `status: proposed`, today's date, `risk: none` for S items ([item risk](../../../docs/criteria.md#building-blocks); blank otherwise, for define), and in `repos` the repo folders this will touch (usually all of the project's repos, if it has only one). Write a one- or two-sentence *Intent* that captures what the user asked for and why. Don't invent requirements.
   - The starting phase's doc from its template, with the title filled in and any details the user already gave placed in the right sections. Leave the rest as template prompts.
5. If the user named a parent initiative, set `parent` and add a log line to the parent's `item.md`: `- <date>: child <NNN> added: <title>`.
6. If the item came from `workspace/inbox.md`, remove that line from the inbox.

## 4. Report

Give the item path, kind, size and starting phase, and the criteria condition that decided the size. Then ask whether to start the first phase. Don't start it unprompted.

If [calibration is due](../../../docs/criteria.md#calibration) (`python3 -I scripts/board.py` prints a `Calibration due` line), say so in one line.
