# Tasks Explained — Feature 002, Phase 1: Setup (Shared Infrastructure)

**Feature**: 002 — LLM Provider Abstraction  
**Phase**: 1 — Setup (Shared Infrastructure)  
**Purpose**: Establish a verified, clean starting point before any code is
refactored — correct branch, clean working tree, captured baselines, and a
complete inventory of legacy config read sites.

> **Convention**: A task section is added to this document only when that
> task's execution is complete. Pending tasks have no entry here; consult
> `specs/002-llm-provider-abstraction/tasks.md` for the full task list.

---

## T001 — Confirm Working Branch and Clean Working Tree ✅

**Completed**: 2026-05-09  
**Status in tasks.md**: `[X]`

---

### 1. What This Task Is and Why It Exists

Feature 002 is a structural refactor of `src/code_analyzer/llm/`. It touches
files that already exist and are tested by 980 passing tests. If the work
accidentally lands on the wrong branch (e.g., `main` or `001-mvp-pipeline`),
undoing it requires a forced history rewrite. That is expensive and risky.

T001 is a two-minute safety check: confirm the correct branch is active,
confirm the working tree is clean (no uncommitted changes from prior work
mixed into the first Feature 002 commit), then formally open Phase 2.

The pre-refactor baselines (T002, T003) and the legacy-config read-site
inventory (T004) are retrospective measurements of the *pre-refactor* state.
They are only valid if taken before any Phase 2 code change lands. T001 is
the gate that guarantees that.

---

### 2. Step-by-Step Execution

#### Step 1 — Check the active branch

```bash
git branch --show-current
```

**Result**: `002-llm-provider-abstraction` ✅

This is the correct feature branch. Work can proceed.

#### Step 2 — Check working-tree cleanliness

```bash
git status
```

**Result**: Three files were modified — the working tree was *not* clean:

```
modified:   multimodule-fixture/domain/pom.xml
modified:   multimodule-fixture/pom.xml
modified:   src/code_analyzer/cli/run_all_cmd.py
```

These files were changed during the pre-implementation pipeline verification
run that happened immediately before Feature 002 work was opened. They needed
to be committed before Phase 2 begins (see Step 3).

#### Step 3 — Remediate: commit the dirty files

Per T001: *"If dirty, stash or commit before proceeding."*

The three files represented two distinct, completed bug fixes. They were
committed in two focused commits — one per logical change — so the git
history remains clean and reviewable:

**Commit 1** — `288f449`

```
fix(fixture): fix Lombok annotation processing for Java 17
```

Files: `multimodule-fixture/pom.xml`, `multimodule-fixture/domain/pom.xml`

**Commit 2** — `0becff0`

```
fix(run-all): --force flag now correctly bypasses the audit gate
```

File: `src/code_analyzer/cli/run_all_cmd.py`

#### Step 4 — Re-confirm cleanliness

```bash
git status
# → nothing to commit, working tree clean ✅
```

T001 complete.

---

### 3. Files Modified — What Changed and Why

#### 3a. `multimodule-fixture/pom.xml`

**What**: Bumped Lombok version from `1.18.32` to `1.18.46` in the root POM's
`<dependencyManagement>` section.

**Why**: The older Lombok version (1.18.32) crashes with a
`java.lang.ExceptionInInitializerError: com.sun.tools.javac.code.TypeTag :: UNKNOWN`
error on Homebrew OpenJDK 17.0.19+. This is a known Lombok compatibility
issue with specific JDK 17 point releases. Version 1.18.46 is the latest
stable release and contains the fix for this internal API change.

**Business impact**: Without this fix, `mvn clean compile` fails for the
`domain` module, which means `multimodule-fixture/` never produces `.class`
files. The scan stage (`jQAssistant`) reads `.class` files to build the
structural graph. A broken fixture means every pipeline test and verification
run produces an empty or partial graph — the entire Feature 002 baseline
(T002) would be invalid.

**Before** (`multimodule-fixture/pom.xml` lines 33–35):
```xml
<groupId>org.projectlombok</groupId>
<artifactId>lombok</artifactId>
<version>1.18.32</version>
```

**After**:
```xml
<groupId>org.projectlombok</groupId>
<artifactId>lombok</artifactId>
<version>1.18.46</version>
```

---

#### 3b. `multimodule-fixture/domain/pom.xml`

**What**: Added an explicit `maven-compiler-plugin` configuration block
scoped only to the `domain` module, with:
- `<annotationProcessorPaths>` pointing at Lombok 1.18.46
- `<fork>true</fork>` to run the compiler in a separate JVM process
- Eleven `--add-exports` JVM flags for the forked compiler process

**Why**: Maven's compiler plugin (3.x) does not reliably trigger Lombok's
annotation processor when Lombok is listed only as a `provided`-scope
dependency. The annotation processor path must be declared explicitly via
`<annotationProcessorPaths>`. Without it, Lombok's `@Builder`, `@Data`, and
`@AllArgsConstructor` annotations are not processed, and the generated
methods (`Greeting.builder()`, `Greeting.build()`, `Greeting.setMessage()`,
etc.) are never produced. The `web` module's `GreetingController` then fails
to compile because it calls those missing methods.

The `--add-exports` flags give the forked compiler process access to
`com.sun.tools.javac.*` internal packages that Lombok needs reflectively on
Java 17. Without them the compiler exits with the `TypeTag::UNKNOWN` crash.

**Why scoped to `domain` only**: The `web` module does NOT use Lombok.
Applying `annotationProcessorPaths` at the root POM level would instruct
Maven to run Lombok's processor against Spring annotations in `web/`, causing
Lombok to crash on Spring-specific annotation types it does not understand.
Scoping the configuration to `domain/pom.xml` keeps Lombok isolated to the
one module that actually needs it.

**Relevant section added to `multimodule-fixture/domain/pom.xml`**:
```xml
<build>
  <plugins>
    <plugin>
      <groupId>org.apache.maven.plugins</groupId>
      <artifactId>maven-compiler-plugin</artifactId>
      <configuration>
        <annotationProcessorPaths>
          <path>
            <groupId>org.projectlombok</groupId>
            <artifactId>lombok</artifactId>
            <version>1.18.46</version>
          </path>
        </annotationProcessorPaths>
        <fork>true</fork>
        <compilerArgs>
          <arg>-J--add-exports=jdk.compiler/com.sun.tools.javac.api=ALL-UNNAMED</arg>
          <arg>-J--add-exports=jdk.compiler/com.sun.tools.javac.code=ALL-UNNAMED</arg>
          <!-- ... 9 more --add-exports flags ... -->
        </compilerArgs>
      </configuration>
    </plugin>
  </plugins>
</build>
```

**Verification**: After this change, `mvn clean compile` from
`multimodule-fixture/` exits `BUILD SUCCESS` for all three modules (`domain`,
`web`, root). Running `javap -p target/classes/com/example/domain/Greeting.class`
now shows all 13 Lombok-generated methods plus the `Greeting$GreetingBuilder`
inner class.

---

#### 3c. `src/code_analyzer/cli/run_all_cmd.py`

**What**: Fixed the `--force` flag not bypassing the audit gate in the
`run-all` command.

**Why**: The `run-all` command chains `scan → enrich (with embedded audit) → synthesize`.
After enrichment, the embedded audit classifies the LLM output quality as
PASS, WARN, or FAILED. When the audit classifies as FAILED, the original code
*always* aborted before synthesize — even when the user had explicitly passed
`--force` to override the gate.

This meant: a user who saw an audit FAILED result, inspected it, decided it
was acceptable, and re-ran with `--force` would still get the same abort.
`--force` was silently ignored.

**Root cause**: The guard condition in `run_all_cmd.py` read:
```python
if audit_exit == 3:          # ← no check of `force` variable
    raise typer.Exit(code=3)
```

**Fix**: Added `and not force` to the condition, and added a second `if`
branch that prints an explicit override message when force is active:

```python
if audit_exit == 3 and not force:      # ← respects the flag
    typer.echo(
        "\nPipeline aborted: audit FAILED.  Synthesize was skipped.",
        err=True,
    )
    raise typer.Exit(code=3)

if audit_exit == 3 and force:          # ← new: explicit override notice
    typer.echo(
        "\nAudit FAILED but --force given — proceeding to synthesize.",
        err=True,
    )
```

**Business logic**: `--force` is an intentional operator override. The audit
gate exists to protect output quality, but an operator who has reviewed the
audit report and decided to proceed despite a FAILED classification should
be able to do so with one explicit flag. Silently ignoring `--force` defeats
the purpose of the flag and forces the operator to work around the issue
(e.g., by running `synthesize` directly), losing the pipeline orchestration
benefits of `run-all`.

**Design principle preserved**: The fix does not lower the default quality
bar — it only unlocks the override path when the operator explicitly requests
it. The audit result is still printed in full regardless of whether `--force`
is set; the only change is whether that result causes an early exit.

---

### 4. Design Decisions Made at T001

#### Decision 1: Two commits, not one

The three dirty files represented two logically separate fixes. Bundling them
into one commit would make the history harder to read (`git log --oneline`)
and harder to cherry-pick or revert in isolation. Two commits — one for the
Java fixture, one for the Python CLI — keep each fix independently traceable.

#### Decision 2: Commit rather than stash

These were completed, verified fixes — not speculative changes. Stashing
completed work risks losing it or forgetting to pop the stash after a long
implementation session. Committed fixes are permanent and visible to any
reviewer who pulls the branch.

#### Decision 3: Use `fix(…)` commit prefix, not `feat(002):…`

The Lombok fix and the `run-all` fix are correctness fixes to existing code.
They are not Feature 002 implementation changes. Using the `fix(…)` prefix
(not `feat(002):`) makes this distinction clear in `git log`. A reviewer
scanning commit messages for Feature 002 changes will correctly skip these
commits and focus on the `feat(002):…` commits that follow.

---

### 5. Checkpoint Confirmation

```
Branch : 002-llm-provider-abstraction  ✅
Tree   : nothing to commit, working tree clean  ✅
```

Phase 1 is open. The next tasks are:

| Task | What it does |
|---|---|
| T002 | Capture pre-refactor pipeline output baseline (scan → enrich → synthesize) |
| T003 | Capture pre-refactor test-suite count (pytest --collect-only) |
| T004 | Inventory legacy `config.llm.{model,max_tokens,api_key_env}` read sites |

Their sections will be added to this document when each is complete.

---

_Document last updated: 2026-05-09_  
_Feature 002 · Phase 1 · Only completed tasks are documented here_
