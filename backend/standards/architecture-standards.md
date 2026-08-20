# ZenduIT architecture standards (scoring input)

This file is read verbatim into the Episode Scoring prompt. It is the authority
for the Code Quality axis and for `standards_adherence`. Edit it directly — no
deploy or code change is needed; the backend re-reads it on restart.

**Status: placeholder.** PRD open question 5 — Andre and Ankita must confirm
these before the first real audit. Until they do, scored `standards_adherence`
verdicts reflect this draft, not agreed policy.

## 1. Module boundaries

- A feature does not reach into another feature's internals. Cross-feature work
  goes through an explicit interface or a shared module, never a deep import.
- Database access stays in the data layer. Route handlers and UI components do
  not build queries.
- Shared code lives in a shared module the moment it has a second caller —
  copy-paste duplication of business logic is a violation even when it works.

## 2. Error handling

- No silent catches. An empty `catch {}`, or a catch that logs and continues as
  if nothing failed, is a violation.
- Failures surface to the caller with enough context to act on. Swallowing an
  error and returning a default value hides breakage.
- External calls (network, database, filesystem) have a defined failure path.

## 3. Scope discipline

- A change touches what the task asked for. Unrequested renames, reformatting,
  dependency bumps, and "while I was in there" refactors mixed into a feature or
  fix are violations regardless of whether they improve the code.
- Deleting or rewriting working code the task did not name requires an explicit
  reason in the session.

## 4. Verification

- A bug fix demonstrates the bug before fixing it and demonstrates it gone after
  — a test, a reproduction, or a recorded manual check.
- New behaviour ships with a test at the level the repo already tests at.
- "It compiles" and "the assistant said it works" are not verification.

## 5. Configuration and secrets

- No secrets, keys, tokens, or internal hostnames in source. Configuration comes
  from the environment.
- No production credentials or production endpoints in local or test code paths.

## 6. Data and migrations

- Schema changes are migrations, never manual edits to a live database.
- Destructive operations (drop, truncate, bulk update without a filter) are
  called out explicitly and reviewed, not slipped into a larger change.

## 7. Working with Claude Code

- The developer states the goal and the constraints before large edits; the
  assistant is not left to choose the architecture unchallenged.
- Generated code is read before it is accepted. Accepting a diff the developer
  did not read is a violation of this standard even when the diff is correct.
- Plan mode (or an equivalent written plan) is expected for feature work of
  medium size and up. It is **not** expected for a scoped bug fix — see the
  role-aware rules in the scoring prompt.
