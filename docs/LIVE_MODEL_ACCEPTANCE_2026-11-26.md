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
