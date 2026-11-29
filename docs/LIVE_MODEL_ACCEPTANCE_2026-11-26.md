# KALDRAX Live-Model Acceptance — 26 November 2026

## Scope

This report includes both successes and failures. Live tests ran using a
project-local Python virtual environment, Docker python:3.13-slim, and native,
loopback-only Ollama. No hosted credentials were required. The production
repositories were not modified.

Models: MiniCPM5 planner, Qwen2.5 3B builder, LFM3 1.7B reviewer, and
LFM3-VL 2B evaluator.

## Measured evidence

- Built-in subtraction fixture: passed once with live four-model agents,
  two real Docker tests, reviewer approval and independent evaluation.
- Independently created leap-year fixture: passed once with four Docker tests
  and all acceptance gates.
- First repeated normal team CLI benchmark: 0/2 successes. Both candidates
  passed Docker tests, but the evaluator rejected evidence; nothing applied.
- Repeated team CLI benchmark after adding evidence correction: 1/2 successes.
  Successful run: 27.39 seconds, 2 Docker tests, reviewer approved, evaluator
  passed, patch applied to a disposable Git fixture. The second run failed
  acceptance correctly. This is not reliable enough for release.
- External public repository: pytoolz/toolz at commit 451af60, cloned into
  a disposable checkout. A seeded defect in toolz/recipes.py countby produced
  2 failed tests and 1 passing baseline test. The live repair did not pass:
  the model removed an unrelated partitionby declaration; Docker reported an
  import error and no patch was applied. Scope-aware prompts and AST checks
  now guard against similar failures, but a successful rerun is still needed.
- Orchestrate CLI: local provider connected, graph planning and three worker
  tasks succeeded on a prose-only CSV test-plan task. Reviewer approved,
  evaluator failed due duplicate criterion keys. A separate attempt failed
  because model-generated task dependencies referenced missing task IDs.
  These errors were rejected. Bounded graph and evaluator corrections were
  added afterward, but repeated success has not been established.

## Implemented improvements

1. Local Ollama selection for normal team and orchestrate CLI execution
   without hosted credentials.
2. Strict model-output formats activated only for the matching agent role;
   other work remains prose-capable.
3. Explicit task file scopes in team CLI, priority source capture, and
   bounded relevant source/test context.
4. Host-generated Git patches from unique exact source replacements.
5. Rejection of broad structured edits and removal of unrelated Python
   declarations; Docker tests remain mandatory.
6. An independently verified evidence ledger that excludes the user objective
   and builder summary from candidate quotes.
7. Bounded correction of citation paraphrases, duplicate criteria, and
   invalid task graphs; final correctness gates remain strict.

## Release criteria still pending

- Three or more independent live team successes across freshly generated
  tasks and repositories with no false-positive completion.
- Complete repair of a defect in an unfamiliar real-world repository.
- Repeated orchestrate CLI success including final verification.
- Security and packaging reviews before production distribution.

Local evidence remains under .kaldrax/validation and is not committed or
uploaded by this report. It may contain task output; it does not include keys.


## Follow-up reliability microbenchmarks — 26 November 2026

The default graph-planner candidates were tested on three separate non-repository
tasks, using strict TaskDecomposer parsing and at most one model-generated
correction per task. Results were: lfm3:1.7b 3/3, openbmb/minicpm5:latest
2/3, qwen3.5:0.8b 1/3. These are schema-validity scores, not user-quality
or full-orchestration success metrics. LFM3 often overdecomposed simple jobs.

Strict evaluator tests supplied a verified Docker patch and expected test
evidence and ran lfm3-vl:2b five independent times with an exact-quote hint
map. All five evaluations passed and provided both verbatim quotes without
a retry. Quote hints are selected verbatim from candidate evidence, but they
are never treated as proof in themselves; the model still must decide
whether the quote supports each criterion, and the final exact-quote check
remains unchanged. The previous full team CLI benchmark remains 1/2;
these controlled results do not supersede it.

Detailed local benchmark reports:
- .kaldrax/validation/planner-graph-reliability.json
- .kaldrax/validation/evaluator-repeat-summary.json


## Function-body implementation and follow-up tests

The builder now supports function_body_edits with exact top-level Python
function names. The host derives the old body from the immutable source
snapshot and preserves the signature, docstring, and all other module-level
statements. A task with an explicit file scope and one named function selects
a compact, source-grounded function-body prompt and local Ollama JSON schema.

The scripted integration and unit tests cover host-generated diffs, signature
and docstring preservation, unsafe function names, invalid indentation,
bad Python syntax, and the Docker-before-review hard gate.

Live outcomes on the disposable pytoolz/toolz seeded-countby defect:

- Focused standalone builder probe: first generation failed 3 Docker tests
  (undefined result); second independent generation passed all 3 tests and
  retained unrelated declarations. This isolated model output was not passed
  through the four-agent acceptance workflow and was not applied.
- Full normal CLI attempts with the expanded and then the compact Python
  body-edit prompt: both failed overall. The most recent four-cycle run
  produced syntactically valid patches that failed real Docker tests, including
  use of an undefined Counter symbol. The workflow correctly skipped review
  and evaluation on failing Docker tests, refused to apply, and returned
  limit_reached. This remains the principal model reliability bottleneck.

The role comparison also tested reviewer judgments on three controlled
patch cases. Both MiniCPM5 and LFM3 1.7B scored 2/3 and mistakenly approved
an out-of-scope diff. Explicit file-scope checks are therefore mandatory
host-side gates and are not delegated to these small review models.

The public-repository case is a seeded defect in genuine open-source code,
not a naturally occurring, unpatched upstream issue. Do not count it as a
successful full-workflow benchmark until all acceptance gates pass repeatedly.


## Three-attempt seeded Toolz benchmark (isolated full workflow)

A repeated run used three separate disposable Git clones of the same seeded
public pytoolz/toolz defect, with identical task text and the same four local
roles (lfm3:1.7b planner, qwen2.5:3b-instruct builder, MiniCPM5 reviewer,
LFM3-VL 2B evaluator). Every checkout initially failed the same tests.

- Attempt 1: limit_reached, no application. First patch passed Git staging but
  accidentally inserted an unrelated partitionby definition into countby,
  causing a Python syntax error (the sandbox reported one failed import test).
  Later edits were out of scope or referenced nonexistent source text.
- Attempt 2: limit_reached, no application. All four candidate patches were
  rejected before Docker because their old-text context did not match the
  original toolz/recipes.py source.
- Attempt 3: limit_reached, no application. Same four exact-source mismatch
  failures; no Docker test or reviewer/evaluator called.
- Total: **0 of 3 full successes**, **0 patches applied**, all three
  failures rejected. These are negative performance results, not a release
  acceptance pass.

The repeated experiments revealed that merely instructing a model to edit
one named function was insufficient: it could emit a raw diff or ordinary
structured edits instead. After the benchmark, the host implementation was
tightened to require exactly one function_body_edits entry for the selected
path/symbol; it rejects raw diffs and other edit formats in named-function
mode. The native Ollama schema now restricts the format, exact path, symbol,
and number of edits, but host validation remains the final authority.

Untracked full evidence: .kaldrax/validation/toolz-repeat-benchmark/summary.json
and per-attempt model workflow outputs. These checkouts must remain disposable;
never use the benchmark to modify a production checkout. Model correctness
across unfamiliar repositories remains the P0 blocker.

## Live four-agent acceptance — 29 November 2026

The bounded-context experiment initially failed (0/1, 46.2 seconds). A
reviewer-format retry experiment also failed (0/1, 50.2 seconds). Both
preserved the checkout. Traces identified repeated misuse of an imported
helper whose definition was omitted from the bounded source snapshot.

With direct local Python import contracts supplied from the captured revision,
a fresh disposable seeded Toolz checkout passed the full four-agent workflow
in 126.0 seconds, on cycle 3. The planner, builder, reviewer and evaluator
used real local Ollama models. The independent reviewer and evaluator both
approved, the patch was applied, and a separate Docker invocation verified
all three unchanged regression tests after application. Only toolz/recipes.py
was modified. This proves one successful seeded real-repository repair, not
repeated success or repair of an unmodified upstream issue.

Evidence: .kaldrax/validation/toolz-import-contract-20261129-080343/summary.json
and the associated CLI report, kept locally rather than uploading raw traces.

The general builder also receives bounded, read-only local dependency source
from resolved repository graph edges and the pinned Git tree. Fixture tests
cover TypeScript, Go, Rust and C, including immutable source provenance,
private-path exclusion, path traversal rejection and preservation of the edit
allowlist. This is graph-guided evidence, not compiler-grade semantic API
resolution; large or unresolved dependencies remain omitted. Live polyglot
repair and repeated independent real-model acceptance remain open.

## Live JavaScript acceptance — 29 November 2026

Added the fixed Node.js TAP verification profile to the isolated Docker
sandbox and team/orchestrate CLI. The initial disposable invoice fixture
failed two of three baseline tests. The first live repair failed; supplying
actual scoped source and .mjs tests then yielded four test-passing candidates,
but the independent evaluator rejected each. Added bounded original dependency
and test evidence to the judge, prioritizing added code over removed lines.
A fresh run with four distinct local Ollama models passed on cycle 2, in
56.3 seconds. Reviewer and evaluator approved, patch application succeeded,
and a separate Node 22 Docker invocation passed all three unchanged tests.
Only src/invoice.mjs changed. Evidence: .kaldrax/validation/node-live-j8eun86t-summary.json
and corresponding CLI report. This is a controlled JavaScript fixture, not
an unfamiliar upstream repository or a mixed-language application repair.
Regression evidence: 90 passed before the evaluator evidence change; 15
 evaluator tests and 7 focused engineering tests passed after it. Repeated
live success and Rust/Go/C execution remain open.
