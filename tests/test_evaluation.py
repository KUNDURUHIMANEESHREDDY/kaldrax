import json

import pytest

from kaldrax.evaluation import CriteriaEvaluator, EvaluationError, LLMEvaluator
from kaldrax.models import Task


def test_deterministic_evaluator_uses_whole_phrase_boundaries_and_records_quote():
    task = Task("Check candidate", ("test", "deployment summary"))
    result = CriteriaEvaluator().evaluate(task, "The test passed. Deployment   summary follows.")
    assert result.passed
    assert result.satisfied == ("test", "deployment summary")
    assert result.evidence[0].quote == "test"


def test_deterministic_evaluator_does_not_accept_substrings():
    task = Task("Check candidate", ("test",))
    result = CriteriaEvaluator().evaluate(task, "The latest tests passed.")
    assert not result.passed
    assert result.missing == ("test",)


class FakeChatClient:
    def __init__(self, output):
        self.output = output
        self.prompts = None

    def complete(self, *, system_prompt, user_prompt):
        self.prompts = (system_prompt, user_prompt)
        return self.output


def test_llm_evaluator_requires_verbatim_evidence_and_derives_overall_pass():
    task = Task("Implement feature", ("unit tests pass", "docs updated"))
    payload = {
        "criteria": [
            {"criterion": "unit tests pass", "passed": True, "evidence": "All unit tests pass."},
            {"criterion": "docs updated", "passed": True, "evidence": "Documentation updated."},
        ]
    }
    result = LLMEvaluator(FakeChatClient(json.dumps(payload))).evaluate(
        task, "All unit tests pass. Documentation updated."
    )
    assert result.passed
    assert result.missing == ()
    assert len(result.evidence) == 2


def test_llm_evaluator_rejects_fabricated_quotes_even_when_judge_says_pass():
    task = Task("Implement feature", ("unit tests pass",))
    payload = {"criteria": [{"criterion": "unit tests pass", "passed": True, "evidence": "Tests ran successfully."}]}
    result = LLMEvaluator(FakeChatClient(json.dumps(payload))).evaluate(task, "No test output was provided.")
    assert not result.passed
    assert result.missing == ("unit tests pass",)
    assert result.evidence == ()


@pytest.mark.parametrize("payload", [
    "not json",
    json.dumps({"result": []}),
    json.dumps({"criteria": [{"criterion": "other", "passed": True, "evidence": "x"}]}),
    json.dumps({"criteria": [{"criterion": "a", "passed": True, "evidence": "a"}, {"criterion": "a", "passed": True, "evidence": "a"}]}),
    json.dumps({"criteria": []}),
])
def test_llm_evaluator_rejects_malformed_or_incomplete_contracts(payload):
    task = Task("Check", ("a",))
    with pytest.raises(EvaluationError):
        LLMEvaluator(FakeChatClient(payload)).evaluate(task, "a")



def test_llm_evaluator_retries_only_for_nonverbatim_supporting_quotes():
    task = Task("Fix parser", ("Docker ran 2 tests",))
    candidate = "Sandbox stderr:\nRan 2 tests in 0.000s\nOK\n"

    class CorrectingClient:
        def __init__(self):
            self.calls = []

        def complete(self, *, system_prompt, user_prompt):
            payload = json.loads(user_prompt)
            self.calls.append(payload)
            evidence = (
                "The sandbox reported it ran two tests successfully."
                if len(self.calls) == 1 else "Ran 2 tests in 0.000s"
            )
            return json.dumps({
                "criteria": [{"criterion": task.acceptance_criteria[0],
                              "passed": True, "evidence": evidence}],
            })

    client = CorrectingClient()
    result = LLMEvaluator(client).evaluate(task, candidate)
    assert result.passed
    assert result.evidence[0].quote in candidate
    assert len(client.calls) == 2
    assert client.calls[1]["citation_retry"]["invalid_quote_criteria"] == ["Docker ran 2 tests"]


def test_llm_evaluator_never_accepts_paraphrases_after_retry():
    task = Task("Check", ("a reviewed task",))
    candidate = "No reviewed result is present."

    class ParaphrasingClient:
        def __init__(self):
            self.calls = 0

        def complete(self, *, system_prompt, user_prompt):
            self.calls += 1
            return json.dumps({
                "criteria": [{"criterion": "a reviewed task", "passed": True,
                              "evidence": "The task was reviewed."}],
            })

    client = ParaphrasingClient()
    result = LLMEvaluator(client).evaluate(task, candidate)
    assert result.passed is False
    assert result.satisfied == ()
    assert result.missing == task.acceptance_criteria
    assert result.evidence == ()
    assert client.calls == 2



def test_llm_evaluator_repairs_duplicate_criterion_schema_once():
    task = Task("Test parser", ("quoted commas", "blank rows"))
    candidate = "Quoted commas are included.\nBlank rows are ignored.\n"

    class DuplicateThenCorrect:
        def __init__(self):
            self.calls = []

        def complete(self, *, system_prompt, user_prompt):
            self.calls.append(json.loads(user_prompt))
            rows = [
                {"criterion": "quoted commas", "passed": True, "evidence": "Quoted commas"},
                {"criterion": "blank rows", "passed": True, "evidence": "Blank rows"},
            ]
            if len(self.calls) == 1:
                rows.append(rows[-1].copy())
            return json.dumps({"criteria": rows})

    client = DuplicateThenCorrect()
    result = LLMEvaluator(client).evaluate(task, candidate)
    assert result.passed
    assert len(result.evidence) == 2
    assert len(client.calls) == 2
    assert "duplicate criterion" in client.calls[1]["schema_retry"]["prior_validation_error"]


def test_llm_evaluator_still_rejects_duplicate_criterion_after_retry():
    task = Task("Check", ("criterion-one",))
    class PersistentDuplicate:
        def __init__(self):
            self.calls = 0

        def complete(self, *, system_prompt, user_prompt):
            self.calls += 1
            row = {"criterion": "criterion-one", "passed": True, "evidence": "criterion-one"}
            return json.dumps({"criteria": [row, row]})

    client = PersistentDuplicate()
    with pytest.raises(EvaluationError, match="duplicate criterion"):
        LLMEvaluator(client).evaluate(task, "criterion-one")
    assert client.calls == 2



def test_llm_evaluator_supplies_short_verbatim_evidence_hints_without_auto_passing():
    from kaldrax.evaluation import _candidate_quote_hints

    candidate = (
        "Patch:\n"
        "@@ -1,2 +1,2 @@\n"
        "+    return left - right\n"
        "Sandbox stderr:\n"
        "Ran 2 tests in 0.001s\n"
        "OK\n"
    )
    criteria = (
        "The patch implements subtraction as left minus right.",
        "Docker verification output reports Ran 2 tests.",
    )
    hints = _candidate_quote_hints(candidate, criteria)
    assert "+    return left - right" in hints[criteria[0]]
    assert "Ran 2 tests in 0.001s" in hints[criteria[1]]
    assert all(excerpt in candidate for rows in hints.values() for excerpt in rows)

    class InspectingClient:
        def complete(self, *, system_prompt, user_prompt):
            payload = json.loads(user_prompt)
            assert payload["potential_verbatim_evidence_quotes"] == hints
            assert "not proof" in payload["evidence_hints_warning"]
            return json.dumps({
                "criteria": [
                    {"criterion": criteria[0], "passed": False, "evidence": ""},
                    {"criterion": criteria[1], "passed": False, "evidence": ""},
                ]
            })

    outcome = LLMEvaluator(InspectingClient()).evaluate(Task("Check", criteria), candidate)
    assert outcome.passed is False
    assert outcome.evidence == ()


def test_semantic_code_hints_rank_added_lines_above_deleted_lines():
    from kaldrax.evaluation import _candidate_quote_hints
    candidate = "-    return helper(values[0])\n+    return values.reduce((sum, value) => sum + helper(value), 0);"
    criterion = "Sum values with helper."
    hints = _candidate_quote_hints(candidate, (criterion,))
    assert hints[criterion][0].startswith("+")
    assert all(quote in candidate for quote in hints[criterion])
