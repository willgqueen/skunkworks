<!--
PR description template. A repo's own PR template (.github/pull_request_template.md) overrides it.
Title: same format as the commit summary, without a ticket id.
Check against "Sensitive content" in docs/criteria.md before opening.
-->
## Summary
<What this changes and why, in two or three sentences.>

<!-- Only in projects that opt in to the PR ticket line (deliver's step 6); never with a closing keyword (Closes, Fixes). -->
Ticket: <ids>

## Changes
- <One bullet per meaningful change>

## Verification
- <How each behavior was checked: tests, commands, manual steps>

## Notes
<Follow-ups, known limits, anything a reviewer should look at closely. Leave out if empty.>

## Auto-decided
<!-- Only when gates passed or decisions were made without the user. Plain words; no workspace paths, links or planning docs (deliver's step 6 rule). -->
- <Gate passed automatically: what the challenge found and how it was fixed>
- <Decision → choice: rationale>
- <Actions authorized without asking>

<Attribution line the harness requires, if any>
