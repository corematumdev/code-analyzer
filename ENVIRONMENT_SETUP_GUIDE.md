# Environment Setup Guide for AI Coding Agents

**Purpose** — This document instructs an AI coding agent (e.g. GitHub Copilot in
VS Code, possibly orchestrated via Spec Kit) how to bring the `code-analyzer`
project to a "ready to develop, ready to run" state on a fresh laptop, after
the user has cloned the repository from GitHub.

**Audience** — AI coding agents and the humans who supervise them.

**Determinism contract** — Every step below has:
1. A precondition (what must already be true).
2. An exact command (no placeholders other than `<...>` for user-supplied values).
3. A postcondition / verification command (how the agent confirms the step succeeded).
4. A failure remediation pointer (where to look when the verification fails).

The agent **MUST NOT** skip a step or proceed past a failed verification.

**Companion document** —
[`ADD_NEW_LLM_PROVIDER_GUIDE.md`](./ADD_NEW_LLM_PROVIDER_GUIDE.md) takes over
once this setup guide finishes successfully. Use that document only after
**Section 7 — Final Verification** in this document passes.

---

## 0. How to use this document

The agent reads this document **top to bottom, once**, and executes each numbered
step in `Section 1` through `Section 7` in order. Within a step, the agent runs
the listed commands and checks the verification result before continuing. If a
verification fails, the agent reads the relevant remediation block, applies the
fix, and re-runs the verification.

Do not parallelise sections. Section dependencies are linear.

---

## 1. System prerequisites

**Goal** — confirm every required external tool is installed and on `PATH`
before touching the project.

| # | Tool | Required version | Installation hint |
|---|---|---|---|
| 1.1 | Python | 3.11 or newer | Use the system package manager or `pyenv` |
| 1.2 | `uv` (Python package manager) | latest | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| 1.3 | Java JDK | 17 or 21 (LTS) | Corporate-provided JDK image is fine |
| 1.4 | Apache Maven | 3.6 or newer | Corporate distribution or `https://maven.apache.org` |
| 1.5 | Git | any recent | Should already be installed |
| 1.6 | jQAssistant | 2.9.1 | Download from `https://jqassistant.org`; extract to `~/tools/jqassistant`; add `~/tools/jqassistant/bin` to `PATH` |
| 1.7 | Neo4j 5.x | optional | Only required if `[graph].backend = "neo4j"` in `config.toml`. For development, prefer `--backend jgf` and skip Neo4j. |

### 1.1 — 1.6: Verification commands

Run all of the following. Every line must produce an exit code of 0 and a
non-empty version string.

```bash
python --version          # expect: Python 3.11.x or newer
uv --version              # expect: uv x.y.z
java -version             # expect: openjdk version "17..." or "21..."
mvn -v                    # expect: Apache Maven 3.6 or newer
git --version             # expect: git version 2.x or newer
jqassistant.sh --version  # expect: jQAssistant 2.9.1
```

If any of these fails, the agent **MUST stop** and instruct the user to install
the missing tool before continuing. Do not attempt to install JDK / Maven /
jQAssistant programmatically — those are platform-specific and require user
consent.

### 1.7: Neo4j (skip for now, recommended)

For first-time setup the agent **MUST** use the JGF (file-based) graph backend,
not Neo4j. This eliminates a moving part. Set `--backend jgf` on every
`code-analyzer scan ...` invocation in this guide.

If the user explicitly requires Neo4j, see
[`specs/001-mvp-pipeline/quickstart.md` § Prerequisites](./specs/001-mvp-pipeline/quickstart.md)
for the Neo4j Desktop / Docker setup steps.

---

## 2. Corporate / restricted-network environment

**Goal** — handle corporate proxy, SSL inspection, and private package mirrors
**before** any `uv sync` is attempted. If the agent is in a non-restricted
environment, skip this entire section.

### 2.1 Proxy

If the user's machine is behind an HTTP proxy, the following environment
variables must be set in the shell **before** running `uv sync`:

```bash
export HTTP_PROXY=http://<proxy-host>:<port>
export HTTPS_PROXY=http://<proxy-host>:<port>
export NO_PROXY=localhost,127.0.0.1,<corporate-internal-domains>
```

The agent **MUST ask the user** for these values rather than guessing them.

### 2.2 Corporate root certificate

If the corporate network performs TLS inspection, `uv` and `pip` must trust the
corporate root CA. Two options:

```bash
# Option A — point requests / pip / uv at the corporate CA bundle:
export REQUESTS_CA_BUNDLE=/path/to/corporate-root-ca.pem
export SSL_CERT_FILE=/path/to/corporate-root-ca.pem

# Option B — disable SSL verification (NOT recommended; only for proof-of-concept):
export UV_INSECURE_HOST=pypi.org,files.pythonhosted.org
```

The agent **MUST prefer Option A**. Only fall back to Option B if Option A
cannot be made to work and the user explicitly confirms.

### 2.3 Private package index

If the corporate environment uses an internal PyPI mirror (e.g. Artifactory or
Nexus), point `uv` at it for the duration of the install:

```bash
export UV_INDEX_URL=https://<corporate-pypi>/simple/
```

### 2.4 Verification

```bash
uv pip list --quiet 2>&1 | head -1   # must not error out with TLS / proxy errors
```

If this command errors, the agent **MUST NOT** proceed to Section 3 (or any
later section). Resolve the network configuration first.

---

## 3. Spec Kit + AI-tool migration (Cursor → GitHub Copilot)

**Goal** — adapt the project's AI-tool integration so that the agent on this
laptop (typically GitHub Copilot in VS Code) finds its repo-level instructions
in the right place, and so that the Spec Kit helper scripts match the laptop's
shell.

**Skip this entire section only if** the office laptop is also using Cursor on
a Mac/Linux shell. In that case the source-environment configuration matches
the new environment exactly and no migration is needed.

### 3.1 Why this section exists

The repository was developed on macOS using **Cursor** + Spec Kit. Several
files in the checkout encode that fact and would mislead a different AI tool
(such as GitHub Copilot) running on a different OS (such as Windows):

| File / directory | What it declares |
|---|---|
| `.specify/init-options.json` | `"ai": "cursor-agent"`, `"integration": "cursor-agent"`, `"context_file": ".cursor/rules/specify-rules.mdc"`, `"script": "sh"` |
| `.specify/integrations/cursor-agent.manifest.json` | Cursor-agent-specific integration manifest |
| `.specify/scripts/bash/` | Sh/bash helper scripts only — **no PowerShell variants** |
| `.cursor/rules/specify-rules.mdc` | Cursor MDC-format file with `alwaysApply: true` front matter — Cursor's mechanism for repo-wide agent instructions |
| `.cursor/skills/` | 14 Cursor-specific agent skill folders (`speckit-specify`, `speckit-plan`, etc.) |

GitHub Copilot uses **different** mechanisms:

- Repo-level instructions live in `.github/copilot-instructions.md` (GitHub's
  documented format — see GitHub's "custom instructions" docs).
- Slash commands (`/speckit.specify`, `/speckit.plan`, etc.) are installed by
  Spec Kit's Copilot integration and live in a different location and format
  than the Cursor "skills" directories.
- Helper scripts must match the laptop's shell: `bash` for macOS / Linux /
  WSL2, `pwsh` (PowerShell) for native Windows.

If this section is skipped on a non-Cursor / non-Mac laptop, the agent will
silently fail to load the project's context, and Spec Kit slash commands may
either be missing or fail with "script not found".

### 3.2 Capture the current Cursor context first

**Action** — read the existing Cursor context file and remember its content.
The agent will need this to verify that the post-migration Copilot context is
equivalent.

```bash
cat .cursor/rules/specify-rules.mdc
```

The first ~3 lines are Cursor MDC front matter (between `---` markers); the
rest is the Spec Kit-generated context block delimited by
`<!-- SPECKIT START -->` and `<!-- SPECKIT END -->`. **That delimited block
is the content that needs to live in the Copilot equivalent file.**

### 3.3 Re-initialize Spec Kit for GitHub Copilot

**Precondition** — Sections 1 and 2 have passed.

**Command (macOS / Linux / WSL2):**

```bash
uvx specify init --here --ai copilot --script sh
```

**Command (native Windows PowerShell):**

```powershell
uvx specify init --here --ai copilot --script ps
```

The agent **MUST ask the user** which OS / shell the laptop uses before
choosing between `--script sh` and `--script ps`.

**What this does** — Spec Kit:

1. Updates `.specify/init-options.json` to declare `"ai": "copilot"` and
   `"integration": "copilot"`, and updates `"context_file"` to point at the
   GitHub Copilot location.
2. Adds `.specify/integrations/copilot.manifest.json` next to the existing
   `cursor-agent.manifest.json`.
3. Creates `.github/copilot-instructions.md` and writes the Spec Kit-generated
   context block into it (the one between `<!-- SPECKIT START -->` and
   `<!-- SPECKIT END -->`).
4. Installs Copilot-compatible definitions for the `/speckit.*` slash-command
   workflow.
5. If `--script ps` is passed, installs PowerShell equivalents under
   `.specify/scripts/ps/` alongside the existing bash scripts.

The `--here` flag tells Spec Kit to operate on the current directory rather
than create a new project. Spec Kit preserves all existing artifacts under
`specs/`, `.specify/memory/`, and `.specify/templates/` — only integration
plumbing changes.

**Verification:**

```bash
grep -E '"ai"|"integration"|"context_file"|"script"' .specify/init-options.json
test -f .github/copilot-instructions.md && echo "Copilot context file present"
ls .specify/integrations/                # must contain copilot.manifest.json
```

The init-options output **MUST** show `"ai": "copilot"` and
`"integration": "copilot"`. The `.github/copilot-instructions.md` file
**MUST** exist.

### 3.4 Verify the Copilot context file matches the Cursor context block

**Action** — confirm that the Spec Kit context block (between
`<!-- SPECKIT START -->` and `<!-- SPECKIT END -->`) inside
`.github/copilot-instructions.md` is byte-equivalent to the same block inside
`.cursor/rules/specify-rules.mdc`.

Spec Kit normally writes the same block to both files during init, but if the
source repo was last regenerated by an older Spec Kit version, the two blocks
may have drifted.

```bash
diff \
  <(awk '/SPECKIT START/,/SPECKIT END/' .cursor/rules/specify-rules.mdc) \
  <(awk '/SPECKIT START/,/SPECKIT END/' .github/copilot-instructions.md)
```

The diff **MUST** produce no output. If it produces a diff, the agent
**MUST** copy the newer block (typically the Cursor one, since that is the
source-of-truth in the checked-in repo) into the Copilot file, replacing only
the content between the START / END markers.

### 3.5 Handle the existing Cursor artifacts — leave them alone

Two important rules:

- **Do not delete `.cursor/rules/` or `.cursor/skills/`.** They are inert
  under GitHub Copilot and harmless. Keeping them means anyone with Cursor
  can still use the project unchanged.
- **Do not try to translate the 14 `.cursor/skills/speckit-*` directories
  into Copilot equivalents by hand.** Spec Kit's Copilot integration installs
  its own slash-command definitions during Section 3.3 — those are
  functionally equivalent. Hand-porting Cursor skills is unnecessary and
  error-prone.

### 3.6 Update the agent's mental model

For the rest of this setup process and all subsequent work on this laptop:

| The agent's source-of-truth for... | Lives at... |
|---|---|
| Repo-level coding instructions | `.github/copilot-instructions.md` (NOT `.cursor/rules/specify-rules.mdc`) |
| Architectural rules | `.specify/memory/constitution.md` (unchanged) |
| Active feature spec / plan / tasks | `specs/<active-feature>/{spec,plan,tasks}.md` (unchanged) |
| Spec Kit slash-command behavior | Whatever Spec Kit's Copilot integration installs (Spec Kit handles this) |
| Helper shell scripts | `.specify/scripts/bash/*.sh` on Mac/Linux/WSL; `.specify/scripts/ps/*.ps1` on native Windows |
| AI-tool / shell flavor declared in repo | `.specify/init-options.json` (`"ai"`, `"integration"`, `"script"`) |

The agent **MUST** read `.github/copilot-instructions.md` once at session
start to internalize the Spec Kit context (paths to `plan.md`, `spec.md`,
`constitution.md`, etc.). After that, it reads the linked artifact files on
demand.

### 3.7 Common pitfalls

**Pitfall — agent reads `.cursor/rules/specify-rules.mdc` instead of the
Copilot file.** This happens if the agent was built with a generic "read all
instruction-like files" heuristic. Mitigation: trust
`.github/copilot-instructions.md` exclusively; the `.cursor/` files are for
Cursor only.

**Pitfall — `uvx specify init` complains the directory is not empty.** The
`--here` flag is required and intentional. If init refuses, check the Spec Kit
version with `uvx specify --version`. Some older versions reject `--here` on
a non-empty directory; upgrade to ≥ 0.8.2.

**Pitfall — Spec Kit installs Copilot slash commands but Copilot does not
see them.** Restart VS Code. The Copilot extension caches discovered
slash-command definitions per session.

**Pitfall — `/speckit.specify` (or other slash command) fails with "script
not found" on Windows.** The shell-script flavor was set wrong at init.
Re-run `uvx specify init --here --ai copilot --script ps` and verify
`.specify/scripts/ps/` now exists.

**Pitfall — paths in the documentation use forward slashes (`output/`,
`src/code_analyzer/`).** This is intentional and works on PowerShell as well
as bash; do not "fix" them to backslashes.

---

## 4. Project setup

**Goal** — install Python dependencies, create `config.toml`, set required
environment variables.

### 4.1 Install Python dependencies

**Precondition** — Sections 1, 2, and 3 have passed.

**Command:**

```bash
uv sync --extra anthropic
```

**What this does** — creates `.venv/`, installs every dependency listed in
`pyproject.toml` (including the `anthropic` SDK, which is an optional extra
under `[project.optional-dependencies]` per Feature 002).

**Verification:**

```bash
uv run python -c "import anthropic; print(anthropic.__version__)"
uv run python -c "import code_analyzer; print('code_analyzer importable')"
uv run code-analyzer --help | head -5
```

The first two commands must print a version / confirmation. The third must
print the Typer help banner without error.

**If verification fails**, the most common cause is corporate-network blockage
during dependency download. Re-check Section 2 and re-run.

### 4.2 Create the local config

**Command:**

```bash
cp config.toml.example config.toml
```

**Postcondition** — a file named `config.toml` exists at the repo root. Do not
edit it yet. The defaults are correct for first-run validation.

**Verification:**

```bash
test -f config.toml && echo "config.toml present"
```

### 4.3 Set the LLM API key environment variable

**Command (Anthropic — the default and only shipped provider):**

```bash
export ANTHROPIC_API_KEY="<the-user-supplied-key>"
```

The agent **MUST ask the user** for the actual key value. Never guess, fabricate,
or hard-code a key. The key is provider-specific:

| Provider | Env var name | Where the key comes from |
|---|---|---|
| `anthropic` | `ANTHROPIC_API_KEY` | The user's Anthropic console |
| (any future provider added per [`ADD_NEW_LLM_PROVIDER_GUIDE.md`](./ADD_NEW_LLM_PROVIDER_GUIDE.md)) | as configured in `[llm.<name>].api_key_env` | the user's vendor / corporate gateway |

**Verification:**

```bash
[ -n "${ANTHROPIC_API_KEY:-}" ] && echo "key set" || echo "key NOT set"
```

The agent **MUST NOT** print the key value itself. The agent **MUST NOT** write
the key to `config.toml`, `.env`, or any other tracked file. Keys live only in
the shell environment.

---

## 5. Build the synthetic test fixture

**Goal** — make sure the embedded multi-module Maven project that the test
suite uses can compile, so subsequent `code-analyzer scan` runs work.

**Command:**

```bash
cd multimodule-fixture && mvn clean compile && cd ..
```

**Verification:**

```bash
test -d multimodule-fixture/domain/target/classes && echo "domain compiled"
test -d multimodule-fixture/web/target/classes    && echo "web compiled"
```

Both checks must succeed.

---

## 6. Smoke test (does not call the LLM)

**Goal** — confirm the full toolchain is wired up by running `scan` against the
synthetic fixture. Scan does not call the LLM, so this step costs $0.

**Command:**

```bash
uv run code-analyzer scan multimodule-fixture/ --backend jgf --output-dir output/ --reset
```

**Verification:**

```bash
test -f output/graph.jgf.json   && echo "graph file written"
ls output/reports/scan-*.md 1>/dev/null 2>&1 && echo "scan report written"
```

Both must succeed. The `output/graph.jgf.json` file should be ~50–500 KB for the
synthetic fixture.

If `scan` fails, the most common cause is jQAssistant not being on `PATH` (1.6)
or the embedded fixture not compiling (Section 5).

---

## 7. Final verification — run the full pytest suite

**Goal** — confirm the project's test suite passes locally, proving every
component is correctly wired together.

**Command:**

```bash
uv run pytest -q
```

**Expected outcome** — at least 920 tests pass, possibly with some skipped
(integration tests gated by `CODE_ANALYZER_LIVE_LLM=1`, jQAssistant, or Maven
markers; those are correctly skipped on a fresh checkout). Zero failures.

**Verification:**

The last line of `pytest` output must contain `passed` (and may contain
`skipped`) but must **not** contain `failed` or `error`.

If any test fails, the agent **MUST** read the failure output, identify the
root cause, and either:

1. Fix it if it is an environment problem (e.g. missing tool, wrong Python
   version) — go back to Section 1.
2. Stop and report to the user if it is a code regression — do **NOT** "fix"
   the test by editing the assertion.

---

## 8. Project map (for the agent's mental model)

After Section 7 passes, the agent has a working project. Before suggesting
edits, the agent should know where things live:

| Path | What lives there |
|---|---|
| `src/code_analyzer/` | All production source code |
| `src/code_analyzer/cli/` | One Typer command per file (`scan_cmd.py`, `enrich_cmd.py`, `synthesize_cmd.py`, `audit_cmd.py`, `run_all_cmd.py`, `cost_cmd.py`, `export_graph_cmd.py`, `import_graph_cmd.py`) |
| `src/code_analyzer/scanner/` | Maven + jQAssistant scan stage (no LLM) |
| `src/code_analyzer/enrichment/` | Per-method LLM enrichment + audit |
| `src/code_analyzer/synthesis/` | Hierarchical Markdown synthesis (LLM) |
| `src/code_analyzer/llm/` | LLM abstraction boundary (Constitution Principle VIII) |
| `src/code_analyzer/llm/provider.py` | The `LLMProvider` Protocol |
| `src/code_analyzer/llm/factory.py` | `build_llm_provider(config)` — the only place that imports concrete provider classes |
| `src/code_analyzer/llm/providers/` | One file per provider (today: `anthropic.py`) — the **only** place vendor SDKs may be imported |
| `src/code_analyzer/llm/types.py` | Provider-neutral types: `LLMCallMetadata`, `LLMError` hierarchy |
| `src/code_analyzer/llm/client.py` | `LLMClient` — backward-compatibility façade (do not import directly in new code; use `build_llm_provider`) |
| `src/code_analyzer/graph/` | Graph backends: `GraphStore` Protocol + `JsonGraphStore` (JGF) + `Neo4jGraphStore` |
| `src/code_analyzer/config.py` | All Pydantic config models (`AppConfig`, `LLMConfig`, `AnthropicSettings`, etc.) |
| `tests/unit/` | Unit tests; do not require external services |
| `tests/integration/` | Integration tests; gated by markers (`requires_jqassistant`, `requires_maven`, `live_llm`) |
| `tests/_fixtures/` | Test-only providers and fixtures (e.g. `echo_provider.py`) |
| `specs/001-mvp-pipeline/` | The MVP feature spec, plan, contracts, quickstart |
| `specs/002-llm-provider-abstraction/` | The pluggable-provider feature spec, plan, contracts, quickstart |
| `.specify/memory/constitution.md` | **Architectural rules** the agent MUST respect on every edit |
| `config.toml.example` | Annotated reference for every config key |
| `pyproject.toml` | Python package metadata, deps, ruff / mypy / pytest config |
| `README.md` | Top-level project overview (entry point for human readers) |
| `multimodule-fixture/` | Synthetic Spring Boot multi-module Maven project used by integration tests |

### 8.1 Architectural invariants (the agent MUST respect these)

These are extracted from `.specify/memory/constitution.md`. The agent must
**never** propose an edit that violates any of them:

1. **Hard Gate I — Layered storage.** The graph carries only structural data
   and reference hashes. Source code, specs, summaries, and Markdown live in
   separate content-addressed stores.
2. **Hard Gate II — Backend abstraction.** All graph access goes through the
   `GraphStore` Protocol. Pipeline code outside `src/code_analyzer/graph/`
   may **never** import `JsonGraphStore` or `Neo4jGraphStore` directly.
3. **Hard Gate III — Grounded specs with confidence.** Every `MethodSpec` field
   carries a `GradedField[T]` with HIGH / MEDIUM / LOW confidence.
4. **Hard Gate IV — Content addressing.** `spec_hash = SHA-256(method_source_bytes)`.
   Idempotent stores; zero LLM calls on unchanged inputs.
5. **Strong Principle V — Reproducibility.** `temperature` is pinned to `0.0`.
   Do not change this and do not expose a knob to change it.
6. **Strong Principle VIII — Single integration points.** Each external tool
   has exactly one module that imports its SDK:
   - LLM providers: each provider's SDK is imported in **exactly one** file
     under `src/code_analyzer/llm/providers/`. Pipeline code uses the
     `LLMProvider` Protocol via `build_llm_provider(config)` only.
   - Graph backends: see Hard Gate II.
   - Maven, jQAssistant, Neo4j driver: each has its own dedicated wrapper
     module.
7. **Strong Principle IX — Verifiable progress.** Every change ships with a
   test that fails before the change and passes after.
8. **Strong Principle X — Error transparency.** Every error message includes
   the actionable next step. No bare `except` clauses.

The architectural enforcement test lives at `tests/unit/test_imports.py` —
it scans the AST of every source file under `src/code_analyzer/` and fails
the build if any of the boundaries above are violated. The agent **MUST**
run `uv run pytest tests/unit/test_imports.py` after any edit to a provider,
graph backend, or factory.

---

## 9. Common errors and remediation

### 9.1 `uv sync` fails with TLS / certificate errors

**Cause** — corporate TLS inspection without the CA bundle wired up.
**Fix** — go back to Section 2.2 and configure `REQUESTS_CA_BUNDLE` and
`SSL_CERT_FILE`. Re-run `uv sync --extra anthropic`.

### 9.2 `uv sync` fails with "package not found"

**Cause** — corporate pip mirror does not have a needed package.
**Fix** — either ask the user to whitelist the package on the mirror, or
configure the mirror to proxy public PyPI.

### 9.3 `code-analyzer --help` errors with `ModuleNotFoundError`

**Cause** — `uv sync` did not finish, or the agent ran `code-analyzer` directly
instead of `uv run code-analyzer`.
**Fix** — always invoke as `uv run code-analyzer ...`. Re-run Section 4.1.

### 9.4 `scan` fails with `JqassistantBinaryNotFoundError`

**Cause** — `jqassistant.sh` is not on `PATH`.
**Fix** — verify Section 1.6 by running `which jqassistant.sh`. If empty, fix
`PATH` in the shell and re-run.

### 9.5 `scan` fails for a single module with "compile failed"

**Cause** — the target Spring Boot project itself has a compile error.
**Fix** — this is a target-code problem, not a `code-analyzer` problem. Fix
the target project's compile error first.

### 9.6 `enrich` fails with "Authentication error"

**Cause** — `ANTHROPIC_API_KEY` not exported, or the key is invalid.
**Fix** — re-run Section 4.3. The key must be exported in the same shell that
runs `code-analyzer enrich`.

### 9.7 `enrich` aborts with "Unexpected API status 500"

**Cause** — Anthropic transient server error. Feature 002 / T075 added retry
logic, but if all 3 retries fail, the run aborts cleanly with partial work
preserved.
**Fix** — wait a minute, then re-run the same `enrich` command. Already-completed
specs are cached; only the missing methods will be re-fetched.

### 9.8 Tests pass but `pytest` reports many skipped

**Cause** — gated integration tests (`requires_jqassistant`, `requires_maven`,
`live_llm`) are correctly skipped because the gate is not active.
**Fix** — this is **not** a problem. Skipped is not failed.

---

## 10. What to do next

After Section 7 passes, the agent's setup work is **complete**. The next action
depends on what the user has asked for:

| If the user asked... | The agent's next step |
|---|---|
| "Run the pipeline against my project" | Read `specs/001-mvp-pipeline/quickstart.md`. Use `code-analyzer scan <path>`, `code-analyzer enrich`, `code-analyzer synthesize` — or `code-analyzer run-all <path> --force` for the combined flow. |
| "Add the Fidelity Gen AI gateway as a new provider" | Read [`ADD_NEW_LLM_PROVIDER_GUIDE.md`](./ADD_NEW_LLM_PROVIDER_GUIDE.md) **immediately**, then follow it step by step. |
| "Add a different new LLM provider" | Same as the previous row. The guide is generic; only the OAuth2 example section is gateway-specific. |
| "Make a change to existing code" | Re-read `.specify/memory/constitution.md` first. Then make the change. Then re-run the relevant test files in `tests/unit/` and `tests/unit/test_imports.py`. |

---

## 11. Document maintenance contract

**This document is canonical.** When a setup step changes (e.g. a new external
tool becomes a hard prerequisite, the package layout shifts, an architectural
invariant is amended), update **this** document and call it out in the same
commit. Do not let `README.md`, `specs/001-mvp-pipeline/quickstart.md`, and this
guide drift apart.

The agent that uses this document **MUST** also fix the document if it
encounters a step that no longer matches reality. Treat the discovery of a
documentation bug as a normal part of the workflow.
