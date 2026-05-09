# Tasks Explained — Feature 002, Phase 1: Setup (Shared Infrastructure)

This document explains each Phase 1 task in plain language, covering what it
does, why it matters, and how it fits the larger Feature 002 (LLM Provider
Abstraction) refactor.

---

## T001 — Confirm the Branch is Correct and the Tree is Clean

### The problem it solves

Feature 002 makes structural changes to `src/code_analyzer/llm/`: it
extracts `AnthropicProvider`, introduces a new `LLMProvider` Protocol,
adds a factory, and slims `LLMClient` into a façade.  If these changes
accidentally land on the wrong branch (e.g., directly on `main` or on the
`001-mvp-pipeline` branch), they could corrupt the MVP's release history.

This task is a two-minute safety check that costs nothing if everything is
correct and prevents a hard-to-undo mistake if something is wrong.

### What T001 does

1. **Branch check** — `git branch --show-current` confirms the active branch
   is `002-llm-provider-abstraction`.  If it isn't, stop immediately and
   switch to (or create) the correct branch before touching any code.

2. **Cleanliness check** — `git status` verifies there are no untracked or
   modified files.  A dirty tree is a risk: if uncommitted changes belong to
   Feature 001 or to a previous verification run, they must be committed or
   stashed before Feature 002 work begins, so there is no ambiguity later
   about what commit introduced a given change.

3. **Remediation if dirty** — T001 does not just check; it also remedies.
   If the tree is dirty, the instruction is to commit or stash before
   proceeding.  In this run, three files were dirty from the pre-implementation
   pipeline verification run:

   | File | What changed |
   |---|---|
   | `multimodule-fixture/pom.xml` | Lombok version bumped to 1.18.46 |
   | `multimodule-fixture/domain/pom.xml` | Lombok annotation-processor fix for Java 17 |
   | `src/code_analyzer/cli/run_all_cmd.py` | `--force` flag bug fix in `run-all` |

   These were committed in two focused commits before Feature 002 work opened.

### Why this matters for Feature 002 specifically

Feature 002 is a refactor — it changes files that already exist (`client.py`,
`config.py`, `test_imports.py`, `pyproject.toml`, `conftest.py`).  The risk
of a refactor is regression: a change that looks correct locally but silently
breaks behavior.  The test-suite baseline (T003) and pipeline output baseline
(T002) are the regression guards, but those baselines are only trustworthy if
they are captured from a clean, known starting state.  T001 is the gate that
establishes that known state.

### Relationship to other Phase 1 tasks

```
T001 (clean branch)
  └─→  T002 (pipeline output baseline — needs a clean checkout)
  └─→  T003 (test-suite count baseline — must be the pre-refactor number)
  └─→  T004 (legacy config read-site inventory — searches the pre-refactor source)
```

T002, T003, and T004 are all retrospective measurements of the pre-refactor
state.  They are only meaningful if they are captured *before* any Phase 2
code changes land.  T001 is the starting gun.

### How to tell T001 is done

```bash
git branch --show-current    # prints: 002-llm-provider-abstraction
git status                   # prints: nothing to commit, working tree clean
```

Both conditions must be true simultaneously.

---

## T002 — Capture the Pre-Refactor Pipeline Baseline (pending)

### The problem it solves

Feature 002's strongest acceptance test (SC-003) is "byte-identical pipeline
output": after the refactor, running `scan → enrich → synthesize` against the
`multimodule-fixture/` project must produce the same Markdown and spec files
as the pre-refactor run, modulo timestamps and run IDs.

You can only make this comparison if you have saved the pre-refactor output
before touching the code.  T002 captures that snapshot now.

### What T002 does

1. Runs the full pipeline — `scan → enrich → synthesize` — against
   `multimodule-fixture/` using the existing `config.toml`.
2. Saves the output documents (`output/docs/`, `output/specs/`,
   `output/summaries/`) into
   `tests/integration/_baselines/pre_refactor_2026-05-08/`.
3. Records the git SHA and a timestamp in a `MANIFEST.txt` file so the
   baseline is traceable to an exact code state.

This directory is gitignored (it contains LLM-generated content which is
large and non-deterministic) but is preserved on disk for the duration of
the Feature 002 development cycle.

### Why it requires a real LLM call

The byte-identity test compares actual LLM-generated Markdown content.
Synthetic or mocked output would not catch a regression in how the
provider's response is parsed, serialized, or stored.  This is the one
place in Feature 002 where a real Anthropic API call is intentional and
required as a baseline measurement.

---

## T003 — Capture the Pre-Refactor Test-Suite Baseline (pending)

### The problem it solves

Feature 002's spec says "all 980 pre-existing tests must continue to pass
after the refactor" (SC-001).  But "980" is only meaningful if you capture
the exact count from the pre-refactor run.  If there were actually 982 tests
or 977 tests at the time Phase 2 begins, using the wrong number in CI
assertions would produce false positives or false negatives.

T003 pins the ground truth.

### What T003 does

1. Runs `pytest --collect-only -q` and saves the collected test count to
   `tests/integration/_baselines/pre_refactor_2026-05-08/test_count.txt`.
2. Runs `pytest -q` and records the exit code as a sanity check (ensuring
   all pre-existing tests are green before any Feature 002 code is touched).

The recorded count is then used throughout Phase 2 (and Phase 3) as the
baseline assertion: every checkpoint must show "all N pre-existing tests
still pass."

---

## T004 — Inventory Legacy Config Read Sites (pending)

### The problem it solves

Before the Feature 002 refactor, some pipeline code reads LLM configuration
directly from `config.llm.model`, `config.llm.max_tokens`, and
`config.llm.api_key_env`.  After the refactor, these fields move into a
per-provider sub-table (`config.llm.anthropic.model`, etc.).

If any read site is missed during the migration, it will silently read
`None` (or a Pydantic default) instead of the configured value.  This is
the kind of subtle regression that does not crash the program but produces
wrong behavior — exactly the kind the Phase 1 inventory is designed to
prevent.

### What T004 does

1. Runs `rg -n 'config\.llm\.(model|max_tokens|api_key_env)' src/` to find
   every source location that reads these three legacy fields.
2. Records each match in a worksheet at
   `specs/002-llm-provider-abstraction/_r3_audit.md`, with columns for:
   - File and line number
   - The exact read expression
   - The post-refactor canonical replacement
     (`config.llm.anthropic.<field>`)
3. This worksheet becomes the concrete checklist for T030 (the migration
   task in Phase 2F), ensuring no site is missed.

### Risk this mitigates

Risk R3 ("scattered config read sites") was identified during Feature 002
planning as a medium-severity risk: the refactor touches `config.py` and
moves the field locations, but the callers are spread across the codebase
(`cost_tracker.py`, CLI commands with dry-run output, etc.).  T004 turns
an open-ended "grep and hope" into a pre-computed checklist with explicit
ownership per row.

---

_Document last updated: 2026-05-09_  
_Covers: Feature 002 Phase 1 tasks (T001–T004)_  
_Note: File named `TASKS_EXPLAINED_002_PHASE_1.md`; the user's original
 request said "PHASE_6" but this file documents Phase 1 tasks, consistent
 with `IMPLEMENTATION_JOURNAL_002_PHASE_1.md`._
