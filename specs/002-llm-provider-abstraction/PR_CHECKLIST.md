# PR Checklist — Feature 002: LLM Provider Abstraction

Use this checklist when raising the pull request for branch `002-llm-provider-abstraction`.
Each item must be verified by the reviewer before approving the PR.

---

## SC-005 — No production source file modified by EchoProvider work (T054, US2 scenario 1)

**What to check:**  
Inspect the EchoProvider commit (`0d9ac0b`) and confirm that
`git show --name-only 0d9ac0b` lists **only** the paths below.
No file under `src/code_analyzer/` may appear.

**Allowed paths in the EchoProvider commit:**

| Path | Reason |
|---|---|
| `tests/_fixtures/__init__.py` | New package marker |
| `tests/_fixtures/echo_provider.py` | EchoProvider implementation |
| `tests/unit/test_echo_provider.py` | EchoProvider behavioral tests |
| `tests/unit/test_provider.py` | T050: echo protocol conformance test added |
| `tests/conftest.py` | T051: `with_echo_provider` fixture added |
| `specs/002-llm-provider-abstraction/tasks.md` | Task tracking |
| `TASKS_EXPLAINED_002_PHASE_3.md` | Documentation |

**Forbidden paths (must NOT appear):**

- `src/code_analyzer/llm/providers/anthropic.py`
- `src/code_analyzer/llm/client.py`
- `src/code_analyzer/llm/factory.py`
- `src/code_analyzer/llm/provider.py`
- `src/code_analyzer/llm/types.py`
- `src/code_analyzer/llm/__init__.py`
- `src/code_analyzer/enrichment/` (any file)
- `src/code_analyzer/synthesis/` (any file)
- `src/code_analyzer/scanner/` (any file)
- `src/code_analyzer/cli/` (any file)
- `src/code_analyzer/config.py`

**Verification command:**

```bash
git show --name-only 0d9ac0b
```

Expected output contains only `tests/`, `specs/`, and documentation paths.

**Rationale (from tasks.md T054):**  
An automated `git diff` test is fragile (depends on what "main" is; fails when
commits are squashed or rebased) and the property is mostly social — "don't sneak
production code into the EchoProvider commits." A clean PR-checklist item is more
reliable than a flaky test.

**Status:** ✅ VERIFIED — commit `0d9ac0b` touches only test and documentation files.

---

## SC-001 — Full test suite passes with zero failures

```bash
uv run pytest --tb=short
```

Expected: all tests pass or are skipped (infrastructure-gated); zero failures.

**Before merge count:** 928 passed, 111 skipped, 0 failed.

---

## SC-002 — Anthropic SDK imported in exactly one source file

The AST gate in `tests/unit/test_imports.py` enforces this at CI time.
Verify it passes as part of the full test suite run above.

---

## SC-005 — Adding EchoProvider modified ≤ 3 production locations

*EchoProvider is a test fixture, so this applies when a real second provider
(Feature 003) is added.  At that point, verify:*

- One new file: `src/code_analyzer/llm/providers/<name>.py`
- One factory dispatch entry: `src/code_analyzer/llm/factory.py`
- One pyproject.toml extras entry: `[project.optional-dependencies]`

No other production files should change.

---

## FR-016 — Dispatch is closed in production code paths

The `with_echo_provider` fixture restores `_VALID_PROVIDERS` to
`frozenset({"anthropic"})` after every test.  Verified by the post-yield
defensive assertion in `tests/conftest.py` and by T055
(`test_dispatch_restored_after_fixture_teardown` — added in next task batch).

---

*This file was created as part of T054 (manual PR-review item, US2 acceptance
scenario 1, SC-005).  Update it as the remaining tasks (T055–T057, T058–T073)
are completed before raising the final PR.*
