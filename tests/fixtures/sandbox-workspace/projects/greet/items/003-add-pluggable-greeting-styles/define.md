# Define: Add pluggable greeting styles

## Goal
A new greeting style can be added in one place, without changing `greet()` or the CLI code.

## In scope
- Styles plain, shout and formal; `--style <name>` on the CLI; `--shout` kept as an alias.

## Out of scope
- Styles loaded from outside the repo.

## Acceptance criteria
1. [ ] `python3 greet.py Ada --style formal` prints `Good day, Ada.`
   - Checked by: test: `main(["Ada", "--style", "formal"])` prints `Good day, Ada.`
2. [ ] `--shout` still works and equals `--style shout`.
   - Checked by: test: `--shout` and `--style shout` print the same line
3. [ ] Adding a style is one new entry in one place, shown in README.
   - Checked by: observation: the styles live in one table, and README shows adding one
4. [ ] `python3 -m unittest` passes, with a test per style.
   - Checked by: command: `python3 -m unittest` → passes, with a test for each of plain, shout and formal

## Assumptions
- Standard library only.
