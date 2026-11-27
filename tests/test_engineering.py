import json
import subprocess

import pytest

from kaldrax.engineering import RepositoryTeamCoordinator
from kaldrax.evaluation import CriteriaEvaluator
from kaldrax.models import RunStatus, Task
from kaldrax.sandbox import SandboxResult
from kaldrax.workspace import RepositoryWorkspace, WorkspaceError
from kaldrax.workspace_sandbox import WorkspaceVerificationSuiteResult


PATCH = """diff --git a/csv_reader.py b/csv_reader.py
--- a/csv_reader.py
+++ b/csv_reader.py
@@ -1,2 +1,6 @@
+import csv
+import io
+
 def parse_rows(source: str) -> list[list[str]]:
-    return [line.split(",") for line in source.splitlines() if line.strip()]
+    rows = csv.reader(io.StringIO(source, newline=""))
+    return [row for row in rows if row and any(field.strip() for field in row)]
"""


class FixedClient:
    def __init__(self, response):
        self.response = response
        self.prompts = []

    def complete(self, *, system_prompt, user_prompt):
        self.prompts.append((system_prompt, json.loads(user_prompt)))
        if "repository implementation agent" in system_prompt:
            return json.dumps({
                "summary": "Use csv.reader to preserve quoted commas and ignore blank CSV rows.",
                "patch": PATCH,
            })
        if "independent repository reviewer" in system_prompt:
            return json.dumps({"approved": True, "findings": [], "summary": "Patch and tests are sound."})
        return self.response


class SuccessfulSandbox:
    def __init__(self, exit_code=0):
        self.exit_code = exit_code
        self.calls = []

    def run_workspace(self, workspace, *, module, module_args, timeout_seconds):
        self.calls.append((workspace, module, module_args, timeout_seconds))
        return SandboxResult(
            exit_code=self.exit_code, stdout="Ran 2 tests in 0.001s\nOK", stderr="", duration_ms=12,
            timed_out=False, output_truncated=False, container_image="fake:latest",
        )


def init_csv_repo(root):
    root.mkdir(parents=True, exist_ok=True)
    (root / "csv_reader.py").write_text(
        'def parse_rows(source: str) -> list[list[str]]:\n'
        '    return [line.split(",") for line in source.splitlines() if line.strip()]\n',
        encoding="utf-8",
    )
    (root / "tests").mkdir()
    (root / "tests" / "test_csv_reader.py").write_text(
        "import unittest\nfrom csv_reader import parse_rows\n\n"
        "class CsvReaderTests(unittest.TestCase):\n"
        "    def test_quoted_commas_are_preserved(self):\n"
        "        self.assertEqual(parse_rows('name,note\\nAda,\\\"hello, world\\\"'), "
        "[['name', 'note'], ['Ada', 'hello, world']])\n\n"
        "    def test_blank_rows_are_ignored(self):\n"
        "        self.assertEqual(parse_rows('a,b\\n\\n , \\n1,2'), [['a', 'b'], ['1', '2']])\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "kaldrax@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "KALDRAX Tests"], check=True)
    subprocess.run(["git", "-C", str(root), "add", "--all"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-qm", "baseline"], check=True)


def make_coordinator(root, sandbox, artifacts=None, *, allowed_paths=None):
    task = Task(
        "Fix CSV parsing for quoted fields and empty rows",
        ("csv.reader", "any(field.strip() for field in row)", "Sandbox verification exit code: 0"),
        project_id="csv-import",
    )
    return RepositoryTeamCoordinator(
        planner=FixedClient("Inspect the parser and its unit tests."),
        builder=FixedClient("unused"),
        reviewer=FixedClient("unused"),
        evaluator=CriteriaEvaluator(),
        workspace_root=root,
        sandbox=sandbox,
        verify_module="unittest",
        verify_args=("discover", "-s", "tests", "-v"),
        max_cycles=1,
        artifact_dir=artifacts,
        allowed_paths=allowed_paths,
    ), task


def test_repository_team_stages_tests_reviews_and_applies_only_on_request(tmp_path):
    root = tmp_path / "repo"
    init_csv_repo(root)
    sandbox = SuccessfulSandbox()
    coordinator, task = make_coordinator(root, sandbox, tmp_path / "artifacts")

    report = coordinator.run(task, apply_changes=True)

    assert report.status is RunStatus.PASSED
    assert report.applied is True
    assert report.reviewer_approved is True
    assert report.verification["exit_code"] == 0
    assert report.evaluation.passed
    assert sandbox.calls[0][1] == "unittest"
    assert "csv.reader" in (root / "csv_reader.py").read_text(encoding="utf-8")
    assert (tmp_path / "artifacts" / f"repo-team-{report.run_id}.json").exists()


def test_repository_team_never_applies_patch_when_sandbox_fails(tmp_path):
    root = tmp_path / "repo"
    init_csv_repo(root)
    coordinator, task = make_coordinator(root, SuccessfulSandbox(exit_code=1))

    report = coordinator.run(task, apply_changes=True)

    assert report.status is RunStatus.LIMIT_REACHED
    assert report.applied is False
    assert "line.split" in (root / "csv_reader.py").read_text(encoding="utf-8")


def test_dry_run_verifies_without_modifying_repository(tmp_path):
    root = tmp_path / "repo"
    init_csv_repo(root)
    coordinator, task = make_coordinator(root, SuccessfulSandbox())

    report = coordinator.run(task, apply_changes=False)

    assert report.status is RunStatus.PASSED
    assert report.applied is False
    assert "line.split" in (root / "csv_reader.py").read_text(encoding="utf-8")


def test_repository_team_rejects_empty_unittest_discovery(tmp_path):
    root = tmp_path / "repo"
    init_csv_repo(root)
    class EmptySuiteSandbox(SuccessfulSandbox):
        def run_workspace(self, workspace, *, module, module_args, timeout_seconds):
            return SandboxResult(
                exit_code=0, stdout="Ran 0 tests in 0.001s\nOK", stderr="", duration_ms=10,
                timed_out=False, output_truncated=False, container_image="fake:latest",
            )
    coordinator, task = make_coordinator(root, EmptySuiteSandbox())
    report = coordinator.run(task, apply_changes=True)
    assert report.status is RunStatus.LIMIT_REACHED
    assert report.verification["test_count"] == 0
    assert report.applied is False
    assert "line.split" in (root / "csv_reader.py").read_text(encoding="utf-8")


def test_planner_is_told_it_only_receives_a_file_manifest(tmp_path):
    root = tmp_path / "repo"
    init_csv_repo(root)
    coordinator, task = make_coordinator(root, SuccessfulSandbox())

    report = coordinator.run(task, apply_changes=False)

    assert report.status is RunStatus.PASSED
    prompt, payload = coordinator.planner.prompts[0]
    assert "not source contents" in prompt
    assert all(set(item) == {"path", "characters"} for item in payload["workspace_manifest"]["files"])
    assert all("content" not in item for item in payload["workspace_manifest"]["files"])
    assert "repository_intelligence" in payload
    assert any(
        edge["target"] == "csv_reader.py"
        for edge in payload["repository_intelligence"]["dependencies"]
    )
    assert "dependencies" in coordinator.builder.prompts[0][1]["repository_intelligence"]
    review_payload = coordinator.reviewer.prompts[0][1]
    assert review_payload["repository_impact"]["changed_paths"] == ["csv_reader.py"]
    assert report.repository_intelligence["changed_paths"] == ["csv_reader.py"]
    assert report.repository_intelligence["relevant_tests"]["csv_reader.py"] == ["tests/test_csv_reader.py"]

def test_repository_team_cancellation_after_planner_stops_before_builder(tmp_path):
    root = tmp_path / "repo"
    init_csv_repo(root)
    sandbox = SuccessfulSandbox()
    coordinator, task = make_coordinator(root, sandbox)
    cancel_file = tmp_path / "cancel.flag"
    coordinator.cancel_file = cancel_file

    def cancel_after_planner(event):
        if event["event_type"] == "planner_completed":
            cancel_file.write_text("cancel", encoding="utf-8")

    coordinator.progress_sink = cancel_after_planner
    report = coordinator.run(task, apply_changes=True)

    assert report.cancelled is True
    assert report.status is RunStatus.FAILED
    assert report.events[-1] == "repository_team_run_cancelled"
    assert coordinator.builder.prompts == []
    assert sandbox.calls == []
    assert "line.split" in (root / "csv_reader.py").read_text(encoding="utf-8")

def test_repository_team_rejects_out_of_scope_patch_before_sandbox_or_review(tmp_path):
    root = tmp_path / "repo"
    init_csv_repo(root)
    sandbox = SuccessfulSandbox()

    unauthorized_patch = """diff --git a/csv_reader.py b/csv_reader.py
--- a/csv_reader.py
+++ b/csv_reader.py
@@ -1,2 +1,2 @@
 def parse_rows(source: str) -> list[list[str]]:
-    return [line.split(",") for line in source.splitlines() if line.strip()]
+    return []
diff --git a/docs/extra.md b/docs/extra.md
new file mode 100644
--- /dev/null
+++ b/docs/extra.md
@@ -0,0 +1 @@
+# outside scope
"""

    class OutOfScopeBuilder(FixedClient):
        def complete(self, *, system_prompt, user_prompt):
            self.prompts.append((system_prompt, json.loads(user_prompt)))
            if "repository implementation agent" in system_prompt:
                return json.dumps({
                    "summary": "Attempt to change a file outside the task scope.",
                    "patch": unauthorized_patch,
                })
            return self.response

    coordinator, task = make_coordinator(
        root, sandbox, allowed_paths=("csv_reader.py",),
    )
    coordinator.builder = OutOfScopeBuilder("unused")

    report = coordinator.run(task, apply_changes=True)

    assert report.status is RunStatus.LIMIT_REACHED
    assert report.applied is False
    assert report.allowed_paths == ["csv_reader.py"]
    assert report.changed_files == []
    assert sandbox.calls == []
    assert coordinator.reviewer.prompts == []
    assert any("task file_scope" in event for event in report.events)
    assert coordinator.builder.prompts[0][1]["allowed_paths"] == ["csv_reader.py"]
    assert not (root / "docs" / "extra.md").exists()
    assert "line.split" in (root / "csv_reader.py").read_text(encoding="utf-8")


class FullSuiteSandbox(SuccessfulSandbox):
    def __init__(
        self, *, exit_code=0, test_count=9, suite_exit_code=None,
        desktop_exit_code=0, ci_quality_exit_code=0,
    ):
        super().__init__(exit_code=exit_code)
        self.test_count = test_count
        self.suite_exit_code = suite_exit_code
        self.desktop_exit_code = desktop_exit_code
        self.ci_quality_exit_code = ci_quality_exit_code
        self.full_calls = []

    def run_workspace_full_suite(self, workspace, *, timeout_seconds, cancel_file=None):
        self.full_calls.append((workspace, timeout_seconds, cancel_file))
        steps = (
            {
                "name": "python_3_11_full_test_suite", "module": "pytest311", "module_args": ["-q"],
                "exit_code": 0 if self.test_count else 1, "test_count": self.test_count,
                "python_version": "3.11",
                "status": "passed" if self.test_count else "failed",
            },
            {
                "name": "python_3_11_deterministic_ci_quality", "module": "ci-quality311",
                "module_args": [], "exit_code": 0, "python_version": "3.11",
                "status": "passed",
            },
            {
                "name": "python_3_11_source_compilation", "module": "compileall311",
                "module_args": ["-q", "."], "exit_code": self.exit_code,
                "python_version": "3.11",
                "status": "passed" if self.exit_code == 0 else "failed",
            },
            {
                "name": "python_3_13_full_test_suite", "module": "pytest", "module_args": ["-q"],
                "exit_code": 0 if self.test_count else 1, "test_count": self.test_count,
                "python_version": "3.13",
                "status": "passed" if self.test_count else "failed",
            },
            {
                "name": "python_3_13_deterministic_ci_quality", "module": "ci-quality",
                "module_args": [], "exit_code": self.ci_quality_exit_code,
                "python_version": "3.13",
                "status": "passed" if self.ci_quality_exit_code == 0 else "failed",
            },
            {
                "name": "python_3_13_source_compilation", "module": "compileall",
                "module_args": ["-q", "."], "exit_code": self.exit_code,
                "python_version": "3.13",
                "status": "passed" if self.exit_code == 0 else "failed",
            },
            {
                "name": "desktop_lint_and_production_build", "module": "desktop",
                "module_args": [], "exit_code": self.desktop_exit_code,
                "status": "passed" if self.desktop_exit_code == 0 else "failed",
            },
        )
        calculated = (
            0 if self.exit_code == 0 and self.ci_quality_exit_code == 0
            and self.desktop_exit_code == 0 and self.test_count > 0 else 1
        )
        overall = calculated if self.suite_exit_code is None else self.suite_exit_code
        return WorkspaceVerificationSuiteResult(
            exit_code=overall,
            stdout=f"{self.test_count} passed\n",
            stderr="",
            duration_ms=25,
            timed_out=False,
            output_truncated=False,
            container_image="registry.example.test/kaldrax-full:latest",
            cancelled=False,
            test_count=self.test_count * 2,
            test_counts={"3.11": self.test_count, "3.13": self.test_count},
            steps=steps,
        )


def test_repository_team_full_profile_requires_tests_and_compilation(tmp_path):
    root = tmp_path / "repo"
    init_csv_repo(root)
    sandbox = FullSuiteSandbox()
    coordinator, task = make_coordinator(root, sandbox)
    coordinator.verify_module = "full"

    report = coordinator.run(task, apply_changes=False)

    assert report.status is RunStatus.PASSED
    assert len(sandbox.full_calls) == 1
    assert report.verification["profile"] == "full-repository"
    assert report.verification["test_count"] == 18
    assert report.verification["test_counts"] == {"3.11": 9, "3.13": 9}
    assert [step["name"] for step in report.verification["steps"]] == [
        "python_3_11_full_test_suite",
        "python_3_11_deterministic_ci_quality",
        "python_3_11_source_compilation",
        "python_3_13_full_test_suite",
        "python_3_13_deterministic_ci_quality",
        "python_3_13_source_compilation",
        "desktop_lint_and_production_build",
    ]
    assert coordinator.reviewer.prompts[0][1]["verification"]["profile"] == "full-repository"


def test_repository_team_full_profile_rejects_zero_test_suite_even_on_green_exit(tmp_path):
    root = tmp_path / "repo"
    init_csv_repo(root)
    sandbox = FullSuiteSandbox(exit_code=0, test_count=0, suite_exit_code=0)
    coordinator, task = make_coordinator(root, sandbox)
    coordinator.verify_module = "full"

    report = coordinator.run(task, apply_changes=True)

    assert report.status is RunStatus.LIMIT_REACHED
    assert report.applied is False
    assert report.verification["exit_code"] == 0
    assert report.verification["test_count"] == 0
    assert "line.split" in (root / "csv_reader.py").read_text(encoding="utf-8")


def test_repository_team_full_profile_rejects_compile_failure(tmp_path):
    root = tmp_path / "repo"
    init_csv_repo(root)
    sandbox = FullSuiteSandbox(exit_code=2, test_count=9)
    coordinator, task = make_coordinator(root, sandbox)
    coordinator.verify_module = "full"

    report = coordinator.run(task, apply_changes=True)

    assert report.status is RunStatus.LIMIT_REACHED
    assert report.applied is False
    assert report.verification["test_count"] == 18
    assert report.verification["exit_code"] == 1
    assert "line.split" in (root / "csv_reader.py").read_text(encoding="utf-8")

def test_repository_team_full_profile_rejects_desktop_build_failure(tmp_path):
    root = tmp_path / "repo"
    init_csv_repo(root)
    sandbox = FullSuiteSandbox(exit_code=0, test_count=9, desktop_exit_code=2)
    coordinator, task = make_coordinator(root, sandbox)
    coordinator.verify_module = "full"

    report = coordinator.run(task, apply_changes=True)

    assert report.status is RunStatus.LIMIT_REACHED
    assert report.applied is False
    assert report.verification["test_count"] == 18
    assert report.verification["exit_code"] == 1
    assert report.verification["steps"][6]["status"] == "failed"
    assert "line.split" in (root / "csv_reader.py").read_text(encoding="utf-8")

def test_repository_team_full_profile_rejects_ci_quality_benchmark_failure(tmp_path):
    root = tmp_path / "repo"
    init_csv_repo(root)
    sandbox = FullSuiteSandbox(ci_quality_exit_code=1)
    coordinator, task = make_coordinator(root, sandbox)
    coordinator.verify_module = "full"

    report = coordinator.run(task, apply_changes=True)

    assert report.status is RunStatus.LIMIT_REACHED
    assert report.applied is False
    assert report.verification["steps"][4]["name"] == "python_3_13_deterministic_ci_quality"
    assert report.verification["steps"][4]["status"] == "failed"
    assert "line.split" in (root / "csv_reader.py").read_text(encoding="utf-8")


def test_structured_edit_generates_valid_contextual_git_patch(tmp_path):
    root = tmp_path / "structured"
    init_csv_repo(root)
    workspace = RepositoryWorkspace(root)
    snapshot = workspace.capture()
    response = json.dumps({
        "summary": "Switch CSV separator for a targeted fixture.",
        "edits": [{
            "path": "csv_reader.py",
            "old": 'line.split(",")',
            "new": 'line.split(";")',
        }],
    })
    summary, patch = RepositoryTeamCoordinator._parse_builder_output(response, snapshot)
    assert "separator" in summary
    assert patch.startswith("diff --git a/csv_reader.py b/csv_reader.py\n")
    assert "line.split(\";\")" in patch
    with workspace.staged_patch(snapshot, patch) as (staged, paths):
        assert paths == ("csv_reader.py",)
        assert 'line.split(";")' in (staged / "csv_reader.py").read_text(encoding="utf-8")
    assert 'line.split(",")' in (root / "csv_reader.py").read_text(encoding="utf-8")


def test_structured_edits_reject_invented_context_and_unseen_paths(tmp_path):
    root = tmp_path / "strict"
    init_csv_repo(root)
    snapshot = RepositoryWorkspace(root).capture()
    for edit in (
        {"path": "csv_reader.py", "old": "divide(left, right)", "new": "return 1"},
        {"path": "secrets.env", "old": "secret", "new": "exfiltrated"},
    ):
        response = json.dumps({"summary": "An unsupported edit", "edits": [edit]})
        with pytest.raises(WorkspaceError):
            RepositoryTeamCoordinator._parse_builder_output(response, snapshot)


def test_repository_team_accepts_structured_edits_only_after_acceptance_gates(tmp_path):
    root = tmp_path / "structured-flow"
    init_csv_repo(root)
    coordinator, task = make_coordinator(root, SuccessfulSandbox())

    class StructuredBuilder:
        def complete(self, *, system_prompt, user_prompt):
            assert "edits" in json.loads(user_prompt)["preferred_response"]
            return json.dumps({
                "summary": "Replace the split parser with csv.reader.",
                "edits": [{
                    "path": "csv_reader.py",
                    "old": '    return [line.split(",") for line in source.splitlines() if line.strip()]',
                    "new": (
                        '    import csv\n'
                        '    import io\n'
                        '    rows = csv.reader(io.StringIO(source))\n'
                        '    return [row for row in rows if row and any(field.strip() for field in row)]'
                    ),
                }],
            })

    coordinator.builder = StructuredBuilder()
    report = coordinator.run(task, apply_changes=True)
    assert report.status is RunStatus.PASSED
    assert report.applied is True
    assert "rows = csv.reader" in (root / "csv_reader.py").read_text(encoding="utf-8")


def test_structured_edits_match_lf_model_text_against_crlf_snapshot(tmp_path):
    from kaldrax.workspace import WorkspaceFile, WorkspaceSnapshot

    root = tmp_path / "windows-line-endings"
    init_csv_repo(root)
    workspace = RepositoryWorkspace(root)
    snapshot = workspace.capture()
    crlf_snapshot = WorkspaceSnapshot(
        root=snapshot.root, head=snapshot.head,
        files=tuple(
            WorkspaceFile(item.path, item.content.replace("\r\n", "\n").replace("\n", "\r\n"))
            for item in snapshot.files
        ),
        omitted_paths=snapshot.omitted_paths,
        total_bytes=snapshot.total_bytes,
        submodule_paths=snapshot.submodule_paths,
    )
    old = 'def parse_rows(source: str) -> list[list[str]]:\n'
    new = 'def parse_rows(source: str) -> list[list[str]]:\n'
    old += '    return [line.split(",") for line in source.splitlines() if line.strip()]\n'
    new += '    return [line.split(";") for line in source.splitlines() if line.strip()]\n'
    response = json.dumps({
        "summary": "Preserve exact line-ending-independent model edits.",
        "edits": [{"path": "csv_reader.py", "old": old, "new": new}],
    })
    _, patch = RepositoryTeamCoordinator._parse_builder_output(response, crlf_snapshot)
    with workspace.staged_patch(snapshot, patch) as (staged, _):
        assert 'line.split(";")' in (staged / "csv_reader.py").read_text(encoding="utf-8")


def test_structured_python_edits_normalize_only_semantics_preserving_whitespace(tmp_path):
    root = tmp_path / "formatting"
    init_csv_repo(root)
    workspace = RepositoryWorkspace(root)
    snapshot = workspace.capture()
    source = next(item.content.replace("\r\n", "\n") for item in snapshot.files if item.path == "csv_reader.py")
    replacement = source.replace('line.split(",")', 'line.split(";")').rstrip("\n") + "\n    "
    response = json.dumps({
        "summary": "Apply the model edit with whitespace-only blank lines and omitted final newline.",
        "edits": [{"path": "csv_reader.py", "old": source, "new": replacement}],
    })
    _, patch = RepositoryTeamCoordinator._parse_builder_output(response, snapshot)
    assert "\n+    \n" not in patch
    with workspace.staged_patch(snapshot, patch) as (staged, _):
        content = (staged / "csv_reader.py").read_text(encoding="utf-8")
        assert content.endswith("\n")
        assert "    \n" not in content
        assert 'line.split(";")' in content


def test_failed_sandbox_stderr_reaches_next_builder_as_untrusted_diagnostic(tmp_path):
    root = tmp_path / "sandbox-feedback"
    init_csv_repo(root)

    class ImportFailureSandbox(SuccessfulSandbox):
        def run_workspace(self, workspace, *, module, module_args, timeout_seconds):
            return SandboxResult(
                exit_code=1, stdout="Ran 1 test in 0.001s\nFAILED",
                stderr="ImportError: cannot import name 'parse_rows' from 'csv_reader'",
                duration_ms=20, timed_out=False, output_truncated=False,
                container_image="fake:latest",
            )

    coordinator, task = make_coordinator(root, ImportFailureSandbox())
    coordinator.max_cycles = 2
    report = coordinator.run(task, apply_changes=False)
    assert report.status is RunStatus.LIMIT_REACHED
    assert len(coordinator.builder.prompts) == 2
    second_feedback = coordinator.builder.prompts[1][1]["feedback"]
    assert any("Untrusted sandbox diagnostic" in item for item in second_feedback)
    assert any("ImportError: cannot import name" in item for item in second_feedback)
    assert 'line.split(",")' in (root / "csv_reader.py").read_text(encoding="utf-8")



def test_repository_acceptance_evaluator_cannot_quote_unverified_objective_or_summary(tmp_path):
    root = tmp_path / "grounded-evidence"
    init_csv_repo(root)
    coordinator, task = make_coordinator(root, SuccessfulSandbox())

    class EvidenceInspector:
        def evaluate(self, task, candidate):
            assert "Objective: " not in candidate
            assert "Summary: " not in candidate
            assert "Patch:\n" in candidate
            assert "+    return [row for row" in candidate
            assert "Sandbox verification exit code: 0" in candidate
            return CriteriaEvaluator().evaluate(task, candidate)

    coordinator.evaluator = EvidenceInspector()
    report = coordinator.run(task, apply_changes=False)
    assert report.status is RunStatus.PASSED



def test_structured_python_edits_cannot_silently_remove_other_public_functions(tmp_path):
    root = tmp_path / "preserve-declarations"
    init_csv_repo(root)
    target = root / "csv_reader.py"
    target.write_text(
        target.read_text(encoding="utf-8")
        + "\ndef preserved_public_function():\n    return 42\n",
        encoding="utf-8",
    )
    subprocess.run(["git","-C",str(root),"add","csv_reader.py"], check=True)
    subprocess.run(["git","-C",str(root),"commit","-qm","add public function"], check=True)
    snapshot = RepositoryWorkspace(root).capture()
    response = json.dumps({
        "summary": "Accidentally deleted an unrelated function.",
        "edits": [{"path": "csv_reader.py",
                   "old": "def preserved_public_function():\n    return 42\n",
                   "new": "# function was deleted\n"}],
    })
    with pytest.raises(WorkspaceError, match="removed existing Python declarations"):
        RepositoryTeamCoordinator._parse_builder_output(response, snapshot)



def test_repository_skips_reviewer_and_evaluator_until_docker_tests_pass(tmp_path):
    root = tmp_path / "docker-gated-review"
    init_csv_repo(root)

    class FailingOnceSandbox(SuccessfulSandbox):
        def __init__(self):
            super().__init__()
            self.sequence = 0

        def run_workspace(self, workspace, *, module, module_args, timeout_seconds):
            self.sequence += 1
            if self.sequence == 1:
                return SandboxResult(
                    exit_code=1, stdout="",
                    stderr="Ran 2 tests in 0.001s\nFAILED (failures=1)",
                    duration_ms=10, timed_out=False, output_truncated=False,
                    container_image="fake:latest",
                )
            return super().run_workspace(
                workspace, module=module, module_args=module_args,
                timeout_seconds=timeout_seconds,
            )

    sandbox = FailingOnceSandbox()
    coordinator, task = make_coordinator(root, sandbox)
    coordinator.max_cycles = 2
    report = coordinator.run(task, apply_changes=True)

    assert report.status is RunStatus.PASSED
    assert report.applied is True
    assert sandbox.sequence == 2
    assert report.cycles[0]["reviewer_skipped"] is True
    assert report.cycles[0]["evaluation_skipped"] is True
    assert len(coordinator.reviewer.prompts) == 1
    assert len(coordinator.builder.prompts) == 2
    assert any(
        "FAILED (failures=1)" in part
        for part in coordinator.builder.prompts[1][1]["feedback"]
    )
    assert report.cycles[1]["verification_exit_code"] == 0



def test_function_body_edits_preserve_signature_docstring_and_other_definitions(tmp_path):
    root = tmp_path / "function-body"
    init_csv_repo(root)
    target = root / "csv_reader.py"
    target.write_text(
        'def parse_rows(source: str) -> list[list[str]]:\n'
        '    """Parse CSV while preserving quoted commas."""\n'
        '    return [line.split(",") for line in source.splitlines() if line.strip()]\n'
        '\ndef unrelated_api():\n    return 42\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(root), "add", "csv_reader.py"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-qm", "add docstring and unrelated function"], check=True)
    workspace = RepositoryWorkspace(root)
    snapshot = workspace.capture()
    proposed = json.dumps({
        "summary": "Use csv.reader only in parse_rows implementation.",
        "function_body_edits": [{
            "path": "csv_reader.py",
            "symbol": "parse_rows",
            "body": (
                '    import csv\n'
                '    import io\n'
                '    rows = csv.reader(io.StringIO(source))\n'
                '    return [row for row in rows if row and any(field.strip() for field in row)]\n'
            ),
        }],
    })
    summary, patch = RepositoryTeamCoordinator._parse_builder_output(proposed, snapshot)
    assert "csv.reader" in patch
    with workspace.staged_patch(snapshot, patch) as (staged, changed):
        assert changed == ("csv_reader.py",)
        text = (staged / "csv_reader.py").read_text(encoding="utf-8")
        assert 'def parse_rows(source: str) -> list[list[str]]:' in text
        assert '"""Parse CSV while preserving quoted commas."""' in text
        assert 'def unrelated_api():\n    return 42' in text
        assert 'rows = csv.reader(io.StringIO(source))' in text
    assert 'line.split(",")' in target.read_text(encoding="utf-8")


@pytest.mark.parametrize("edit", [
    {"path": "csv_reader.py", "symbol": "invented_function", "body": "    return 1\n"},
    {"path": "csv_reader.py", "symbol": "parse_rows", "body": "return 1\n"},
    {"path": "csv_reader.py", "symbol": "parse_rows", "body": "    return (\n"},
    {"path": "../out.py", "symbol": "parse_rows", "body": "    return 1\n"},
])
def test_function_body_edits_reject_invalid_source_or_unmatched_symbols(tmp_path, edit):
    root = tmp_path / "invalid-function"
    init_csv_repo(root)
    snapshot = RepositoryWorkspace(root).capture()
    proposed = json.dumps({"summary": "Invalid edit", "function_body_edits": [edit]})
    with pytest.raises(WorkspaceError):
        RepositoryTeamCoordinator._parse_builder_output(proposed, snapshot)


def test_repository_team_accepts_function_body_edits_after_checks(tmp_path):
    root = tmp_path / "function-end-to-end"
    init_csv_repo(root)
    coordinator, task = make_coordinator(root, SuccessfulSandbox())

    class BodyBuilder:
        def complete(self, *, system_prompt, user_prompt):
            assert "function_body_edits" in json.loads(user_prompt)["python_function_response"]
            return json.dumps({
                "summary": "Repair the CSV parser implementation.",
                "function_body_edits": [{
                    "path": "csv_reader.py", "symbol": "parse_rows",
                    "body": (
                        '    import csv\n    import io\n'
                        '    rows = csv.reader(io.StringIO(source))\n'
                        '    return [row for row in rows if row and any(field.strip() for field in row)]\n'
                    ),
                }],
            })

    coordinator.builder = BodyBuilder()
    report = coordinator.run(task, apply_changes=True)
    assert report.status is RunStatus.PASSED
    assert report.applied
    assert "csv.reader" in (root / "csv_reader.py").read_text(encoding="utf-8")



def test_explicit_python_function_objective_selects_bounded_body_edit_mode(tmp_path):
    root = tmp_path / "focused-function-mode"
    init_csv_repo(root)
    coordinator, default_task = make_coordinator(
        root, SuccessfulSandbox(), allowed_paths=("csv_reader.py",),
    )
    task = Task(
        "Repair parse_rows in csv_reader.py to handle quoted CSV data.",
        default_task.acceptance_criteria,
        project_id="csv-repair",
    )

    class ScopeAwareBuilder:
        def complete(self, *, system_prompt, user_prompt):
            payload = json.loads(user_prompt)
            assert payload["edit_mode"] == "python-function-body"
            assert payload["function_target"]["path"] == "csv_reader.py"
            assert payload["function_target"]["symbol"] == "parse_rows"
            assert "return [line.split" in payload["function_target"]["source"]
            return json.dumps({
                "summary": "Repair only the parse_rows body.",
                "function_body_edits": [{
                    "path": "csv_reader.py",
                    "symbol": "parse_rows",
                    "body": (
                        '    import csv\n    import io\n'
                        '    rows = csv.reader(io.StringIO(source))\n'
                        '    return [row for row in rows if row and any(field.strip() for field in row)]\n'
                    ),
                }],
            })

    coordinator.builder = ScopeAwareBuilder()
    result = coordinator.run(task, apply_changes=True)
    assert result.status is RunStatus.PASSED
    assert result.changed_files == ["csv_reader.py"]


def test_function_body_rejects_new_undefined_global_before_docker(tmp_path):
    root = tmp_path / "undefined-python-name"
    init_csv_repo(root)
    snapshot = RepositoryWorkspace(root).capture()
    bad = json.dumps({
        "summary": "Incorrect use of a nonexistent Counter helper",
        "function_body_edits": [{
            "path": "csv_reader.py",
            "symbol": "parse_rows",
            "body": "    return Counter(source)\n",
        }],
    })
    with pytest.raises(WorkspaceError, match="undefined module/global names: Counter"):
        RepositoryTeamCoordinator._parse_builder_output(bad, snapshot)


def test_function_body_allows_existing_imports_local_imports_and_builtins(tmp_path):
    root = tmp_path / "imported-python-names"
    init_csv_repo(root)
    snapshot = RepositoryWorkspace(root).capture()
    good = json.dumps({
        "summary": "Use local module import and builtin functions",
        "function_body_edits": [{
            "path": "csv_reader.py",
            "symbol": "parse_rows",
            "body": (
                "    import csv\n"
                "    return list(csv.reader(source.splitlines()))\n"
            ),
        }],
    })
    _, patch = RepositoryTeamCoordinator._parse_builder_output(good, snapshot)
    assert "+    import csv" in patch


def test_function_body_preflight_preserves_preexisting_global_names():
    original = "def use_runtime_setting():\n    return SETTINGS\n"
    changed = "def use_runtime_setting():\n    return SETTINGS or {}\n"
    detect = RepositoryTeamCoordinator._unresolved_top_level_function_names
    assert detect(original, "use_runtime_setting") == {"SETTINGS"}
    assert detect(changed, "use_runtime_setting") == {"SETTINGS"}
