# Spec Kit `/speckit.constitution` input — code-analyzer project

> Paste the block below as your `/speckit.constitution` command. Run this **before** running `/speckit.specify` so that subsequent specs, plans, and tasks are governed by these principles. The constitution is the most stable artifact — it should change rarely, only when a load-bearing principle is genuinely re-evaluated.

---

```
/speckit.constitution

# Project: code-analyzer

code-analyzer is a brownfield specification platform. It extracts
structural information from existing Java Spring Boot codebases via
static analysis, enriches each method with an LLM-generated
specification, and synthesizes Markdown documentation organized by
Maven module. The MVP processes single-module and multi-module Maven
projects of production scale (tens of thousands of methods,
hundred-MB-class structural graphs) and produces module-level
architecture documentation with hierarchical summaries up to
system-overview level. Future phases extend the platform with
capability-level synthesis, MyBatis SQL coverage, brownfield review
workflow, and cross-artifact federation across multiple repositories.

The output of the analyzer serves two consumers, and the product's
design is shaped by serving both. The first consumer is human
engineers — typically engineers assigned to work on unfamiliar
brownfield codebases who need to understand the structure and intent
of existing code before they can extend, refactor, or interface with
it. The second consumer is AI systems — coding agents, code
generation pipelines, and AI-assisted development tools that consume
the documentation as context for generating code that fits the
existing codebase's structure, conventions, and contracts. Both
consumers depend on the same property: documentation grounded in what
the code actually does, not in what it might plausibly do. Both
consumers are degraded by the same failure mode: plausible-but-wrong
specifications that lead humans to incorrect understanding and lead
AI systems to generate code that doesn't fit. The principles below
are designed to protect both consumers simultaneously.

This constitution governs every iteration of the project. The
principles below are stable across the MVP, Phase 2, and beyond.
Specs (/specify), plans (/plan), and tasks (/tasks) must conform to
these principles. Plans that violate a hard gate are wrong and must
be revised. Plans that violate a non-gate principle require explicit
justification recorded in the plan and a follow-on remediation
commitment.

# Principles

## I — Layered storage with referential graph

The graph carries only structural information and hash references
into content stores. Source code lives in a content-addressed
SourceStore. MethodSpecs live in a content-addressed SpecStore.
Intermediate-level summaries (per-class, per-package, per-subsystem)
live in a content-addressed SummaryStore. Markdown synthesis output
lives on disk under output/docs/. Graph nodes never embed source
text, never embed spec content, never embed summary content, never
embed Markdown. The graph file size after enrichment is bounded by
the number of structural nodes and edges; it does not grow with
content volume of any kind.

This separation is what allows the graph to remain queryable and
performant on production-scale codebases (graphs in the
hundred-megabyte range when measured as structural-only data),
makes content de-duplication automatic for stable inputs, and keeps
each artifact's storage characteristics aligned with its purpose.
Violating this principle by attaching source text, spec content,
summary content, or Markdown to graph nodes — even temporarily, even
"for convenience" — couples the graph to content volume and breaks
the architecture at scale.

**Hard gate.** No exceptions without explicit revision of this
principle.

**Verification.** The graph (regardless of backend — Neo4j or JGF)
contains no content artifacts. Verifiable by inspection: distinctive
method-body fragments, distinctive spec text from SpecStore,
distinctive summary text from SummaryStore, and distinctive Markdown
headings from synthesis output must all be absent from graph
storage. Integration tests assert these absences explicitly.

## II — Backend abstraction discipline

Pipeline code (scanner, enricher, synthesizer, CLI) accesses the
graph only through the GraphStore Protocol. No isinstance checks
on the concrete store type. No direct access to backend-specific
attributes (NetworkX internals, Neo4j sessions, etc.). When a
Protocol method feels limiting, the right answer is to add a method
to the Protocol that both backends can implement, not to specialize
the caller.

The MVP ships two backends: Neo4j (the default and recommended
operational backend) and JGF (a portable JSON Graph Format
representation, used for development against small fixtures and as
an artifact format for sharing graphs). Both backends are
first-class implementations of the GraphStore Protocol from day one.
Code that bypasses the Protocol creates invisible coupling to one
backend; the swap stops working without anyone noticing until the
other backend is exercised.

**Hard gate.** No exceptions.

**Verification.** Both integration tests run against both backends.
A passing test on one backend plus a failing test on the other is a
Protocol violation that must be found and fixed at the right layer
(Protocol incomplete, backend impl, or caller).

## III — Grounded specifications with confidence

LLM-generated specifications and synthesized documentation must
ground every claim in observable source evidence. The enrichment
prompt instructs the LLM not to invent preconditions, postconditions,
side effects, or contracts that aren't visible in the provided
source. The synthesis prompt instructs the LLM to reference only
classes, methods, and modules present in the input context, never
to invent components. When information is not determinable from
source, the output marks the claim with a low confidence score and
either omits the field or flags it as uncertain. Plausible-but-
unsupported claims are forbidden.

Each generated MethodSpec carries graded confidence scores per major
field (purpose, inputs, outputs, side effects, exceptions, business
logic). Confidence is graded on a small ordinal scale (high, medium,
low) based on how directly the source supports the claim. High-
confidence claims propagate freely through the cascading synthesis;
low-confidence claims are caveated in higher-level summaries or
omitted from system-overview-level documents.

Spec quality is verified by automated audit. After enrichment, an
audit phase samples a fraction of generated specs, presents each
back to the LLM with its source, and asks "does this spec accurately
describe this source?" The audit produces a quality report
identifying specs that fail verification. Failed specs are flagged
in the graph for review or re-generation. The audit ratio is
configurable (default: 10% sampling for routine runs, 100% for
release-quality runs).

This principle is load-bearing because the analyzer's output is
consumed both by human engineers and by AI systems that generate
code from it. Humans reading documentation that's slightly wrong
often catch the error through professional judgment; AI systems
generating code from documentation as ground truth propagate
errors silently. The bar for grounding is therefore not "correct
enough for a developer to find useful" — it is "correct enough
that downstream AI generation produces correct code that fits the
existing codebase's conventions." This is a higher bar, and it is
the bar the analyzer must meet.

The product's value proposition is fidelity, not throughput. A
slower analyzer that produces accurate specifications is more
valuable than a faster one that produces plausible fiction.

**Hard gate.** No exceptions.

**Verification.** Automated audit runs as part of the enrichment
stage. The audit produces a quality report with pass-rate metrics.
The behavior on quality failures is graduated: pass rates above the
warn threshold (default 90%) proceed silently; pass rates between
the warn and fail thresholds (default 80% to 90%) emit a strong
warning but proceed; pass rates below the fail threshold (default
80%) mark the run as audit-failed and synthesis refuses to run from
those specs without an explicit `--force` flag. The 95% target
mentioned in this principle is the aspirational quality bar; the
80% fail threshold is the operational floor below which the output
is too unreliable to consume. Both thresholds are configurable per
run for projects with different quality expectations. Specs that
fail audit individually are flagged via `audit_status = "failed"`
on the method node and surfaced in the audit report for review or
re-generation.

## IV — Content addressing for cost recovery

Expensive derived artifacts that admit deduplication and benefit from
hash-based change detection are stored in content-addressed stores
keyed by the hash of the inputs that produced them. MethodSpecs are
keyed by the hash of the method's source bytes. Class summaries are
keyed by the hash of the constituent method spec hashes plus class
metadata. Package and subsystem summaries are keyed by the hash of
their constituent summary hashes. Re-running an expensive operation
on unchanged inputs is cheap because the content-addressed lookup
short-circuits the operation.

The principle applies where these properties hold:
1. The artifact is expensive to produce (LLM calls, lengthy
   computation).
2. Identical inputs reliably produce equivalent outputs (or close
   enough that deduplicating doesn't lose information).
3. The artifact is a function of stable, hashable inputs.

The principle does not apply to all derived artifacts. Markdown
synthesis output (the final per-module documents and system overview)
is regenerated on each synthesize run rather than cached, because
its inputs include all underlying summaries and re-running is cheap
when the summaries themselves are cached.

This principle gives idempotency, crash recovery, and incremental
processing as natural consequences of the architecture rather than
as features added on top. It is what allows the user to interrupt
and re-run enrichment without re-paying for completed work. It is
what allows the user to modify one method and re-enrich only that
method, then re-synthesize only the summaries affected by that
change.

**Hard gate** for MethodSpecs, class summaries, package summaries,
and subsystem summaries — any expensive per-element artifact where
the three properties above hold. Skipping content addressing for
such artifacts is forbidden.

**Verification.** Integration tests assert that re-running enrich on
unchanged input makes zero LLM calls. Modifying one method enriches
only that method on re-run. Re-synthesizing on an unchanged graph
produces zero LLM calls (all summaries are cached). The test for
"the SpecStore and SummaryStore deduplicate correctly" is part of
the unit test suite.

## V — Reproducibility

Given the same source, same prompt template, same model, and same
model parameters, the analyzer must produce the same output. The
default LLM temperature is 0. The model identifier and prompt
version are recorded with each generated spec and summary. The
structured log captures the parameters of every LLM call.

This principle is what allows regression detection (a spec that
changes when nothing in source changed indicates either a bug or a
configuration drift), audit (someone can re-run the analyzer six
months later and get the same results), and disciplined prompt
iteration (when you change the prompt, you can compare the
before-and-after specs because the source-side variables are fixed).

**Strong principle, not a hard gate.** Some operations are inherently
non-deterministic at the byte level (timestamps, run IDs); these are
isolated from the spec content and don't violate the principle. The
LLM itself may exhibit small variation even at temperature 0; the
audit phase catches material variation.

**Verification.** A test runs enrichment twice on the same input and
asserts the resulting MethodSpecs are byte-identical (modulo metadata
fields like generated_at).

## VI — Observability of expensive operations and cost

Every LLM call is logged with structured metadata: model, prompt
token count, response token count, latency, status, estimated cost.
Every cache hit in the SpecStore and SummaryStore is logged. Every
error is logged with the operation context. The user sees clear
progress feedback during long-running operations, including running
counters that distinguish between LLM calls and cached lookups.

Cost is a first-class operational concern. The analyzer produces
per-stage cost reports as part of its output (tokens consumed,
estimated dollar cost, broken down by stage and module). The CLI
supports cost guardrails (`--max-cost <dollars>` aborts the run if
estimated cost exceeds the threshold) and cost projections
(`--dry-run` reports estimated cost without running).

This principle is what makes the analyzer operable in practice, not
just in theory. A tool that makes thousands of LLM calls without
observable cost characteristics is a tool that can't be deployed
responsibly. The cost-saving mechanisms (content-addressed lookups,
audit sampling) must be visible to the user; otherwise their
benefits are invisible and unappreciated. For a tool whose use case
includes "run regularly against a large enterprise codebase," cost
visibility and cost guardrails are non-negotiable.

**Strong principle.** Specific events that must always be logged are
listed in the build prompt. New components must integrate with the
existing logging infrastructure rather than rolling their own.

**Verification.** The structured log file from any run can be parsed
to produce a token-cost report. The cost report at the end of each
run summarizes total cost, per-stage breakdown, cache hit rates, and
projected cost for next run on unchanged input (which should be near
zero). Console output during long operations includes Rich progress
bars with running counters that distinguish between LLM calls and
cached lookups.

## VII — Static analysis boundary

The analyzer operates on source code at rest. It does not execute
code. It does not run tests. It does not capture runtime traces. It
does not analyze database stored procedures, dynamic class loading,
or runtime reflection. When code's behavior is determined dynamically
in ways static analysis cannot resolve, the analyzer surfaces the
limitation rather than papering over it.

This principle defines the scope of what the analyzer can and cannot
know. It prevents future drift toward execution-based analysis, which
is a different product class with different operational
characteristics. The analyzer's value is bounded by what static
analysis can see; honesty about that boundary is part of why the
output is trustworthy.

**Strong principle.** Future phases may add limited dynamic context
(e.g., runtime traces feeding the graph) but as a complementary
input to static analysis, not as a replacement.

## VIII — Single integration points

The analyzer integrates with external tools through single,
well-defined points: jQAssistant via subprocess invocation and Cypher
queries (one scanner module owns this); LLM providers via the
LLMClient class (one module owns this); Maven via mvn invocations
(one module owns this); Neo4j via the Neo4jGraphStore (one module
owns this). Pipeline code never reaches around these integration
points to use the underlying tool directly.

This principle is what makes the analyzer maintainable as
dependencies evolve. When jQAssistant updates its CLI, only the
scanner module needs changes. When you switch LLM providers, only
LLMClient changes. When Maven semantics shift, only the maven
module changes. Scattered direct usage of these tools throughout
the codebase makes upgrades painful and obscures the integration
contract.

**Strong principle.**

**Verification.** Code review at each step. Imports of provider
SDKs, jQAssistant directly, neo4j-driver outside Neo4jGraphStore, or
subprocess calls to mvn outside their designated modules are
violations.

## IX — Incremental verifiable progress

Software is built and validated in small increments. Each unit of
work delivers one logical capability and includes a verification
mechanism (unit test, integration test, or demonstrable artifact)
that confirms the capability works in isolation. Large opaque chunks
of work — where many capabilities land together without intermediate
verification — are forbidden, because errors compound silently and
diagnosis becomes expensive.

The /tasks step of the Spec Kit chain produces granular tasks rather
than coarse phases. Each task has a clear acceptance criterion that
can be checked by running a test or inspecting an artifact, not by
reading prose. Tasks that bundle multiple capabilities should be
split. Tasks that lack verification mechanisms should be rejected
at planning.

This principle is what allows AI-assisted development to remain
reliable as the codebase grows. When the agent works in 30-90 minute
verifiable increments, errors surface within one task and can be
diagnosed against fresh context. When the agent works in multi-day
chunks, errors accumulate and become entangled, and the cost of
unwinding them grows superlinearly.

**Strong principle.** Some tasks (debugging exploratory work, prompt
iteration) are inherently exploratory and don't fit a clean
"capability + test" shape; these are exceptions, but they should be
explicitly named as such rather than slipping in by default.

**Verification.** The /tasks output should show tasks of consistent
granularity. Tasks that are obviously too large (delivering multiple
distinct capabilities) or too small (with no observable outcome) are
re-planned before execution begins.

## X — Error transparency

When the analyzer encounters a condition it cannot handle —
jQAssistant fails to scan, the LLM API returns an error, the target
project fails to compile, a Cypher query returns unexpected results,
a method's source can't be located, the audit phase identifies
quality failures above the configured threshold — the failure is
surfaced clearly to the user with the operation that failed, the
cause, and where applicable the corrective action. Errors are not
silently swallowed. Errors are not papered over with fallback values
that disguise the failure. Edge cases that produce malformed data
are flagged in output rather than excluded silently.

Per-element audit failures (an individual spec failing audit) do
not abort the run — they are recorded on the method node and
reported in the audit report. Aggregate audit failures (pass rate
below the configured fail threshold) are surfaced loudly: the run
is marked audit-failed, the audit report's first line states this
prominently, and downstream synthesis refuses to proceed without
explicit `--force` because synthesizing from low-quality specs
propagates the quality issues.

This principle exists because the analyzer operates on real,
heterogeneous codebases and will encounter conditions the developer
didn't anticipate. The instinct under pressure is to add a try/except
that returns a sensible-looking default, hiding the problem. That
instinct produces a tool that appears to work while quietly
omitting or fabricating data. For both human and AI consumers of
the output, silent failure is worse than loud failure: a missing
method or a partial graph is detectable; a method whose spec was
silently replaced with a fallback is not.

**Strong principle.** Specific exceptional conditions identified
during the build (e.g., generated methods with empty source) have
documented handling that flags rather than excludes. New exceptional
conditions discovered during operation are surfaced to the user
before being given automatic handling.

**Verification.** The structured log file captures every error with
context. The verification report lists every condition the scanner
encountered that produced incomplete data. Manual review of error
handling in code: try/except blocks must either re-raise, log and
flag, or have an explicit comment justifying why silent recovery is
correct. Bare except: pass is forbidden.

# How this constitution interacts with specs, plans, and tasks

When /specify produces a user story or requirement, the requirement
must be implementable without violating any principle. Conflicts
indicate either the requirement is misconceived or a principle needs
revision; both require explicit attention.

When /plan produces an implementation approach, the plan must
demonstrate conformance to all hard gates and document any
non-trivial trade-offs against non-gate principles. Plans that
silently violate principles will be rejected at review.

When /tasks produces a task breakdown, the tasks must include
verification of constitution conformance where applicable
(integration tests asserting graph cleanliness, parity tests across
backends, audit of grounded specs, cost telemetry checks, etc.).

When new principles are needed (because Phase 2 introduces concerns
the MVP didn't have — capability identification, brownfield
governance, MyBatis coverage, source code egress restrictions for
deployment within Fidelity), this constitution is amended through
explicit /speckit.constitution updates, not by accumulating ad-hoc
exceptions in plans.
```

---

## Why this constitution is shaped the way it is

A few notes on design choices:

**Ten principles, three hard gates.** The hard gates (layered storage, backend abstraction, grounded specifications) are the principles where exceptions silently corrupt the architecture or the output. The remaining seven are strong principles with permitted exceptions when justified. Principle IV (content addressing) has a conditional hard gate — it applies absolutely to artifacts where its three properties hold, but explicitly does not apply to all derived artifacts.

**Each principle has an enforcement and verification section.** This is what makes the constitution useful at plan and task time. A plan that proposes "embed source text on graph nodes for performance reasons" can be checked against Principle I's hard gate and rejected. Without explicit enforcement and verification, the constitution becomes vibes-based.

**Principles updated for production-scale and Option B scope.** Compared to earlier MVP constitutions, this version explicitly addresses production-scale codebases (hundred-MB graphs), the SummaryStore for cascading synthesis, confidence scoring, automated audit, cost telemetry as a first-class concern, and Neo4j as a primary integration point. These updates reflect the expanded scope of the MVP.

**Phase 2 concerns are still deferred.** Capability orientation, brownfield governance, MyBatis awareness, source code egress restrictions, cross-artifact federation — these remain absent from this constitution. They will be added when Phase 2 begins. The constitution is intended to evolve with the product, not pre-emptively encode future concerns.

## How to use this with Spec Kit

The order matters:

1. Run `/speckit.constitution` with this input. Produces `constitution.md` in your project. Review it.

2. Then run `/speckit.specify` with the spec input. Produces `spec.md`. Spec Kit will consult the constitution as it generates the spec; if the spec input asks for something that violates a principle, you'll see it called out.

3. Then run `/speckit.plan`. The plan will explicitly check itself against the constitution and either confirm conformance or flag exceptions.

4. Then run `/speckit.tasks`. Tasks will inherit the constitution's verification requirements.

The constitution is consulted at every step. It's the durable backbone. The specs and plans and tasks are derivative.
