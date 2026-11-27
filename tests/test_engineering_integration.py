"""Docker-backed integration: repair an actual failing CSV parser project."""
import os

import pytest

from test_engineering import init_csv_repo, make_coordinator, SuccessfulSandbox, PATCH
from kaldrax.engineering import RepositoryTeamCoordinator
from kaldrax.evaluation import CriteriaEvaluator
from kaldrax.models import RunStatus, Task
from kaldrax.workspace_sandbox import WorkspaceSandboxRunner


@pytest.mark.skipif(
    os.getenv("KALDRAX_RUN_DOCKER_INTEGRATION") != "1",
    reason="set KALDRAX_RUN_DOCKER_INTEGRATION=1 when Docker is available",
)
def test_actual_repository_patch_test_review_apply_cycle_runs_in_docker(tmp_path):
    root = tmp_path / "csv-project"
    init_csv_repo(root)
    task = Task(
        "Fix CSV parsing so quoted commas are preserved and blank rows are ignored",
        ("csv.reader", "any(field.strip() for field in row)", "Sandbox verification exit code: 0"),
        project_id="csv-import-integration",
    )
    helper, _ = make_coordinator(root, SuccessfulSandbox())
    coordinator = RepositoryTeamCoordinator(
        planner=helper.planner,
        builder=helper.builder,
        reviewer=helper.reviewer,
        evaluator=CriteriaEvaluator(),
        workspace_root=root,
        sandbox=WorkspaceSandboxRunner(workspace_root=tmp_path / "sandbox"),
        verify_module="unittest",
        verify_args=("discover", "-s", "tests", "-v"),
        timeout_seconds=30,
        max_cycles=1,
    )

    report = coordinator.run(task, apply_changes=True)

    assert report.status is RunStatus.PASSED
    assert report.applied is True
    assert report.verification["exit_code"] == 0
    combined_output = report.verification["stdout"] + report.verification["stderr"]
    assert "test_quoted_commas_are_preserved" in combined_output
    assert "test_blank_rows_are_ignored" in combined_output
    assert "csv.reader" in (root / "csv_reader.py").read_text(encoding="utf-8")


class RecoveringPatchBuilder:
    """Scripted model: first emits a patch that fails tests, then repairs it."""

    BAD_PATCH = """diff --git a/csv_reader.py b/csv_reader.py
--- a/csv_reader.py
+++ b/csv_reader.py
@@ -1,2 +1,2 @@
 def parse_rows(source: str) -> list[list[str]]:
-    return [line.split(",") for line in source.splitlines() if line.strip()]
+    return []
"""

    def __init__(self):
        self.requests = []

    def complete(self, *, system_prompt, user_prompt):
        import json
        self.requests.append(json.loads(user_prompt))
        patch = self.BAD_PATCH if len(self.requests) == 1 else PATCH
        return json.dumps({
            "summary": "Repair CSV parsing using a verified implementation.",
            "patch": patch,
        })


def _actual_docker_coordinator(root, sandbox_root):
    helper, task = make_coordinator(root, SuccessfulSandbox())
    coordinator = RepositoryTeamCoordinator(
        planner=helper.planner,
        builder=helper.builder,
        reviewer=helper.reviewer,
        evaluator=CriteriaEvaluator(),
        workspace_root=root,
        sandbox=WorkspaceSandboxRunner(workspace_root=sandbox_root),
        verify_module="unittest",
        verify_args=("discover", "-s", "tests", "-v"),
        timeout_seconds=30,
        max_cycles=2,
    )
    return coordinator, task


@pytest.mark.skipif(
    os.getenv("KALDRAX_RUN_DOCKER_INTEGRATION") != "1",
    reason="set KALDRAX_RUN_DOCKER_INTEGRATION=1 when Docker is available",
)
def test_actual_docker_recovers_from_first_failing_patch(tmp_path):
    """Recovery must use Docker's real failing test results before applying."""
    root = tmp_path / "csv-recovery"
    init_csv_repo(root)
    coordinator, task = _actual_docker_coordinator(root, tmp_path / "sandbox")
    builder = RecoveringPatchBuilder()
    coordinator.builder = builder

    report = coordinator.run(task, apply_changes=True)

    assert report.status is RunStatus.PASSED
    assert report.applied is True
    assert report.reviewer_approved is True
    assert report.evaluation is not None and report.evaluation.passed
    assert len(report.cycles) == 2
    assert report.cycles[0]["verification_exit_code"] != 0
    assert report.cycles[1]["verification_exit_code"] == 0
    assert report.cycles[1]["verification_test_count"] == 2
    assert len(builder.requests) == 2
    assert builder.requests[1]["previous_patch"] == builder.BAD_PATCH
    assert any("Sandbox verification did not pass" in note for note in builder.requests[1]["feedback"])
    assert "csv.reader" in (root / "csv_reader.py").read_text(encoding="utf-8")
    assert "patch_applied_to_repository" in report.events


@pytest.mark.skipif(
    os.getenv("KALDRAX_RUN_DOCKER_INTEGRATION") != "1",
    reason="set KALDRAX_RUN_DOCKER_INTEGRATION=1 when Docker is available",
)
def test_actual_docker_reviewer_rejection_keeps_checkout_unchanged(tmp_path):
    """Passing real tests must never override an independent reviewer veto."""
    root = tmp_path / "csv-review-veto"
    init_csv_repo(root)
    coordinator, task = _actual_docker_coordinator(root, tmp_path / "sandbox")
    coordinator.max_cycles = 1

    class RejectingReviewer:
        def complete(self, *, system_prompt, user_prompt):
            import json
            assert json.loads(user_prompt)["verification"]["exit_code"] == 0
            return json.dumps({
                "approved": False,
                "findings": ["Explicit review veto for acceptance-gate regression."],
                "summary": "Reject despite successful sandbox tests.",
            })

    coordinator.reviewer = RejectingReviewer()
    report = coordinator.run(task, apply_changes=True)

    assert report.status is RunStatus.LIMIT_REACHED
    assert report.applied is False
    assert report.verification is not None and report.verification["exit_code"] == 0
    assert report.reviewer_approved is False
    assert report.reviewer_findings
    assert "line.split" in (root / "csv_reader.py").read_text(encoding="utf-8")


@pytest.mark.skipif(
    os.getenv("KALDRAX_RUN_DOCKER_INTEGRATION") != "1",
    reason="set KALDRAX_RUN_DOCKER_INTEGRATION=1 when Docker is available",
)
def test_actual_docker_evaluator_rejection_keeps_checkout_unchanged(tmp_path):
    """Passing Docker and reviewer gates is insufficient if evaluator rejects."""
    from kaldrax.models import Evaluation

    root = tmp_path / "csv-evaluator-veto"
    init_csv_repo(root)
    coordinator, task = _actual_docker_coordinator(root, tmp_path / "sandbox")
    coordinator.max_cycles = 1

    class RejectingEvaluator:
        def evaluate(self, task, evidence):
            assert "Sandbox verification exit code: 0" in evidence
            assert "Reviewer approved: True" in evidence
            return Evaluation(
                passed=False, satisfied=(), missing=("Independent acceptance not proven",),
                evaluator="scripted-acceptance-veto",
            )

    coordinator.evaluator = RejectingEvaluator()
    report = coordinator.run(task, apply_changes=True)

    assert report.status is RunStatus.LIMIT_REACHED
    assert report.applied is False
    assert report.reviewer_approved is True
    assert report.evaluation is not None and report.evaluation.passed is False
    assert "line.split" in (root / "csv_reader.py").read_text(encoding="utf-8")



@pytest.mark.skipif(
    os.getenv("KALDRAX_RUN_DOCKER_INTEGRATION") != "1",
    reason="set KALDRAX_RUN_DOCKER_INTEGRATION=1 when Docker is available",
)
def test_actual_docker_accepts_host_derived_function_body_patch(tmp_path):
    import json

    root = tmp_path / "csv-function-body"
    init_csv_repo(root)
    coordinator, default_task = _actual_docker_coordinator(root, tmp_path / "sandbox")
    coordinator.allowed_paths = ("csv_reader.py",)
    coordinator.max_cycles = 1

    class BodyBuilder:
        def complete(self, *, system_prompt, user_prompt):
            payload = json.loads(user_prompt)
            assert payload["edit_mode"] == "python-function-body"
            assert payload["function_target"]["symbol"] == "parse_rows"
            return json.dumps({
                "summary": "Fix CSV parsing in one function body.",
                "function_body_edits": [{
                    "path": "csv_reader.py",
                    "symbol": "parse_rows",
                    "body": (
                        '    import csv\n    import io\n'
                        '    rows = csv.reader(io.StringIO(source, newline=""))\n'
                        '    return [row for row in rows if row and any(field.strip() for field in row)]\n'
                    ),
                }],
            })

    coordinator.builder = BodyBuilder()
    task = Task(
        "Fix parse_rows in csv_reader.py so quoted commas and blank rows work.",
        default_task.acceptance_criteria,
        project_id="csv-function-body-integration",
    )
    report = coordinator.run(task, apply_changes=True)
    assert report.status is RunStatus.PASSED
    assert report.applied is True
    assert report.reviewer_approved is True
    assert report.verification["exit_code"] == 0
    assert report.verification["test_count"] == 2
    text = (root / "csv_reader.py").read_text(encoding="utf-8")
    assert "csv.reader" in text
