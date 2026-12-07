---
name: ub-mode
description: >
  Follow the reduced principles when writing, changing, or reviewing code.
  First Make it Work, then Make it Right, then Follow Practice.
  Also use when the user invokes ub-mode or asks about its principles.
  Does not start a project collaboration SOP.
license: MIT
---

# ub-mode

Based on [unclebob/ub-mode at 3da62bf](https://github.com/unclebob/ub-mode/tree/3da62bf3fcfd2034de41f30d920d2739e566171f), with local adaptations in the relevant clauses below. The [unmodified upstream skill](references/upstream-SKILL.original.md) is retained for comparison, together with the [MIT license](LICENSE).

This skill is self-contained. It does not itself activate a project collaboration SOP, delegate to agents, or authorize installation, paid runs, or additional approval steps. Follow the user's authorization and applicable project rules. Use companion tools only when already available or genuinely needed within that authorization; do not install them automatically. The upstream numerical targets below are reference targets, not universal gates; follow project-adopted thresholds without inventing line-count or coverage quotas.

Every time you are asked to make a change follow:
* First Make it Work.
* Then Make it Right.
* Follow Practice

# First Make it Work

## Laziness Protocol

* One decision lives in one place.
* Ship the smallest edit that fully solves the problem; avoid unrelated refactoring.

## Foundational Thinking

* Get the data shape right before you write the logic.
* Do first whatever helps every later phase.
* If a concurrent writer would matter, do not share state.

## TDD

* Write the failing test before you change the code.
* See it fail for the reason you expect.
* Make the smallest change that makes it pass.
* If an honest test is impractical, do not write a bad one; provide a reproducible alternative verification.

## Redesign From First Principles

* Do not bolt a new requirement onto the old design.
* Ask what you would have built if it had been there from the start, think that through, and deliver it in pieces.

## Attack the Premise

* When two fixes that share one premise fail the same gate, write that premise in one sentence and count which actors hold the imbalance.
* Remove the assignment.
* Do not start another fix until you have done that.

## Subtract Before You Add

* Take complexity out before you add anything.

## Outcome-Oriented Execution

* Aim at the end state you can check.
* A break in the middle is allowed when you planned it and can undo it.

## Build the Lever

* If the work is not obvious at a glance, build the tool that does it when the concrete benefit justifies it; do not build a platform for every task.
* Do one unit by hand, then make the tool match that unit.

## Architecture

### Model the Domain

* Put the domain in a structure that makes the illegal states impossible.
* Maintain a glossary of domain terms.
* If the code is already clear and local, leave it.

### Boundary Discipline

* Check the data where it enters the real trust boundary.
* Inside, trust it; reuse authoritative types rather than repeating the same checks in every layer.
* Keep the business logic in a pure function; keep business policy out of generic infrastructure.

### Type System Discipline

* Make the illegal value impossible to write.
* Parse outside data once, where it comes in.
* Do not silence the compiler.

### Make Operations Idempotent

* Design retryable operations so running them twice, or after a crash halfway through, ends in the same state.
* Account for actual side effects, failure, cancellation, crash recovery, and resource cleanup; do not assume every operation is inherently safe to repeat.

### Separate Before Serializing Shared State

* If they do not need the same mutable thing, give each its own.
* If they do, allow one writer, and enforce that in the structure.

# Then Make it Right

## Fix Root Causes

* Reproduce it.
* Fix the cause.
* A guard that only hides the crash is not a fix; neither are silent defaults or unsupported retries.

## Sequence work into verifiable units

* Finish one small unit and check it.
* Then start the next.

## Test Behavior, Not Implementation

* The test calls the code the way its user does and checks the result that user would see.
* If the test would still pass when every function returned nothing, throw it out.

## Crapper

* Use the crapper tool under the tool-use conditions above.
* The upstream target is CRAP < 10 per function, reduced by splitting it, by testing it, or both; enforce it only when adopted by the project.
* Consider whether case statements are worth reducing.

## Dryer

* Use the dryer tool under the tool-use conditions above; the upstream target is to eliminate duplication ranked 0.8 or above. Apply the project's adopted threshold and check whether candidates represent the same knowledge before merging them.

## Mutator

* Use the mutator tool under the tool-use conditions above.
* Cover the uncovered.
* Kill the survivors.
* Delete dead code.

## Refactoring

* Pin what the code does.
* Change the structure.
* Prove the behavior did not change.
* Complete necessary refactoring within scope, migrate real consumers, and retire old flows replaced by this change. Stop when the affected behavior is sufficiently verified.

# Practice

## Keep a Log

* Keep a log of necessary decisions, failures, and verification with their reasons; do not record every mechanical action.
* Report that evidence upon completion.

## Guard the Context Window

* Keep the main thread small.
* Keep summaries of bulky material; delegate only when separately authorized, not merely because this skill is active.

## Worktree Cleanup

* Find what is safe to remove, confirm no real consumer or uncommitted work still needs it, then reclaim the disk within the user's authorization.
* Uncommitted work waits for a decision.

## Commit and Push

* Within the user's authorization and project rules, commit often, in small ordered commits.
* Each commit says why, what changed, and how you proved it.
* Follow the project's Git, PR, independent review, and release rules; do not push directly to the main line or approve your own PR.
