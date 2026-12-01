# KALDRAX Release Runbook

Two release tracks ship from this repo:

1. **PyPI package** (`kaldrax` Python package) — `.github/workflows/release.yml`, triggered by tags `v*.*.*`.
2. **v0.6 memory evidence gate** — `memory-release-gate` job in `.github/workflows/ci.yml`, triggered by tags `v0.6.*`.

A green regular CI run does **not** mean v0.6 is release-ready. The release gate below is the actual blocker.

---

## Part 1 — PyPI trusted publishing (one-time setup)

`release.yml` publishes with OIDC trusted publishing (no stored tokens). Configure both sides once:

### GitHub side
1. Create an environment named `pypi`:
   - Web: Settings → Environments → New environment → `pypi` (add protection rules / required reviewers if desired).
   - CLI: `gh api -X PUT repos/KUNDURUHIMANEESHREDDY/kaldrax/environments/pypi`

### PyPI side
2. On PyPI, open project `kaldrax` → Publishing → "Add a new publisher" → GitHub:
   - Owner: `KUNDURUHIMANEESHREDDY`
   - Repository: `kaldrax`
   - Workflow filename: `release.yml`
   - Environment name: `pypi`

### Publishing
3. Push a version tag, e.g. `git tag v0.6.0 && git push origin v0.6.0`.
   `release.yml` builds wheel+sdist (`python -m build`), validates with `twine check`, and publishes via `pypa/gh-action-pypi-publish` using the OIDC token. First run may need the PyPI project created (register the name by uploading once or claiming it).

---

## Part 2 — v0.6 memory evidence and release gate (the human review gate)

### Current gate inventory (audited 2026-11-30, commands below)

| Dataset | File | Cases | Reviewed | Approvals |
|---|---|---|---|---|
| Retrieval | `benchmarks/memory_retrieval_kaldrax_v1.json` (`kaldrax_public_repository_engineering_v1` 1.0.0, source rev `5cd04935…`) | 36 queries (+37 memories) | **0 / 36 pending** | dataset annotation: pending; privacy screening: pending |
| Contradiction | `benchmarks/memory_contradictions_v1.json` (`kaldrax-contradiction-v1` v2) | 50 pairs | **0 / 50 pending** | dataset approval: pending |
| Extraction | `benchmarks/memory_extraction_v1.json` (`kaldrax-memory-extraction-v1` v2) | 30 cases (70 proposed claims) | **0 / 30 pending** | dataset approval: pending |

All labels are currently `assistant_proposed_pending_human_review`. The deterministic CI profile already passes locally:

```
python -m kaldrax.cli memory quality-report --profile ci   # -> status "passed"
```

The annotate/review machinery was dry-run verified (a test decision recorded as `decision_source: "human"` and the session resumed correctly). The remaining work is the **human** review itself — an agent performing it does not count: `model-review` and `auto-approve-proposals` are recorded as exploratory and can never satisfy the human gates.

### Step-by-step human review

Run from the repo root with Python 3.11+ (`pip install -e .` or `PYTHONPATH=src`):

```powershell
# 1) Retrieval benchmark: review all 36 queries (approve / reject / modify the proposed
#    relevant-memory IDs), then grant the two separate approvals. Exports are write-once,
#    hash-addressed, under .kaldrax/benchmark-exports/.
python -m kaldrax.cli memory benchmark-annotate `
  --dataset benchmarks/memory_retrieval_kaldrax_v1.json `
  --reviewer "<your-reviewer-id>" --version 1.0.0
# per-query decisions are recorded via:
#   memory benchmark-review-update --dataset ... --reviewer <id> --session <path> `
#     --action query --query-id <id> --decision approve [--memory-id ...]
# then:
#   memory benchmark-review-update ... --action dataset-approval --approval approve
#   memory benchmark-review-update ... --action privacy-approval --approval approve --privacy-confirmation "..."
# (the desktop Memory → Benchmark review panel exposes the same flow)

# 2) Contradiction (50) and extraction (30) labels, with per-dataset typed approval.
#    Reviewed exports land in benchmarks/reviewed/.
python -m kaldrax.cli memory quality-review --reviewer "<your-reviewer-id>"
# per-case:
#   memory quality-review-update --reviewer <id> --action case --kind contradiction `
#     --case-id <id> --decision approve [--expected-conflict true|false]
#   memory quality-review-update --reviewer <id> --action case --kind extraction `
#     --case-id <id> --decision approve [--expected-claims-json '...']
# then per dataset:
#   memory quality-review-update --reviewer <id> --action dataset-approval --kind contradiction --approval approve --confirmation "..."
#   memory quality-review-update --reviewer <id> --action dataset-approval --kind extraction --approval approve --confirmation "..."
# write-once attestation manifest:
#   memory quality-approve --reviewer "<your-reviewer-id>"
```

State is resumable (session JSON under `.kaldrax/`, bound to source-file hashes — it refuses to resume against changed datasets). Review sessions and exports are local operator data and are gitignored.

### Commit the evidence, wire the variables, tag

```powershell
# 3) Commit the approved/reviewed exports and the attestation manifest to the repo:
git add benchmarks/reviewed benchmarks/memory_quality_review_v1.json   # + retrieval export copy if used as dataset
git commit -m "docs: v0.6 reviewed memory benchmark evidence"

# 4) Point the tag workflow at exactly those committed paths (repo variables):
gh variable set KALDRAX_RETRIEVAL_DATASET    --body "benchmarks/reviewed/<retrieval-export>.json"
gh variable set KALDRAX_CONTRADICTION_DATASET --body "benchmarks/reviewed/<contradiction-export>.json"
gh variable set KALDRAX_EXTRACTION_DATASET    --body "benchmarks/reviewed/<extraction-export>.json"
# provider variables/secrets needed by the release gate job:
gh variable set KALDRAX_MODEL            --body "<model>"
gh variable set KALDRAX_BASE_URL         --body "https://api.openai.com/v1"
gh variable set KALDRAX_EMBEDDING_MODEL  --body "text-embedding-3-small"
gh variable set KALDRAX_EMBEDDING_BASE_URL --body "https://api.openai.com/v1"
gh secret set KALDRAX_API_KEY
gh secret set KALDRAX_EMBEDDING_API_KEY   # or reuse KALDRAX_API_KEY

# 5) Tag ruleset: Settings → Rulesets → New tag ruleset:
#    Target tags: v0.6.* ; require status check "v0.6 memory evidence and release thresholds".
#    Without this ruleset an admin can still create a tag while the check is failing.

# 6) Tag and push. The memory-release-gate job runs:
#    memory quality-report --profile release --live-extraction \
#      --dataset <reviewed retrieval> --contradiction-dataset <reviewed contradiction> \
#      --extraction-dataset <reviewed extraction> --approval-file benchmarks/memory_quality_review_v1.json
git tag v0.6.0
git push origin v0.6.0
```

Release-profile floors (from `benchmarks/memory_release_thresholds_v1.json`): retrieval recall@3 ≥ 0.65, hybrid NDCG delta ≥ −0.03, contradiction P/R/F1 ≥ 0.8, extraction P/R/F1 ≥ 0.7 + evidence-valid rate ≥ 0.95, Brier ≤ 0.25, ECE ≤ 0.2, minimum sample sizes 36 queries / 50 contradiction pairs / 30 extraction cases / 60 claims / 30 confidence observations. Recalibrate thresholds as the held-out corpus grows.

---

## Verified during preparation (2026-11-30)

- `python -m kaldrax.cli memory benchmark-review-state --dataset benchmarks/memory_retrieval_kaldrax_v1.json --reviewer gate-audit --session <tmp>` → loads 37 memories / 36 queries, all pending.
- `python -m kaldrax.cli memory quality-review-state --reviewer gate-audit --session <tmp>` → contradiction 50/0 reviewed, extraction 30/0 reviewed, approvals pending.
- `memory benchmark-review-update ... --action query --query-id q-local-architecture --decision approve` in a temp session → recorded `status: approved`, `decision_source: "human"`; state reload shows the decision (resumable session works).
- `python -m kaldrax.cli memory quality-report --profile ci` → exit 0, `"status": "passed"`.
- `python -m build` + `twine check dist/*` → PASSED (after fixing `[project.urls]` to this repository).
