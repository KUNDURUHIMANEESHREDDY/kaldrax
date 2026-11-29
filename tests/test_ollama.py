import json
from urllib.error import URLError

import pytest

from kaldrax.budgets import RunBudget
from kaldrax.llm import LLMProviderError
from kaldrax.ollama import LocalOllamaClient


class FakeResponse:
    def __init__(self, data):
        self.data = json.dumps(data).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, limit):
        return self.data[:limit]


def test_native_ollama_disables_thinking_and_records_actual_usage():
    seen = {}

    def opener(req, timeout):
        seen["url"] = req.full_url
        seen["payload"] = json.loads(req.data)
        seen["timeout"] = timeout
        return FakeResponse({
            "message": {"role": "assistant", "content": '{"ok":true}', "thinking": "not surfaced"},
            "prompt_eval_count": 12,
            "eval_count": 8,
        })

    budget = RunBudget(max_calls=1)
    client = LocalOllamaClient(
        model="test-model", budget=budget, opener=opener,
        base_url="http://127.0.0.1:11434", timeout=14, max_tokens=250,
    )
    result = client.complete_with_usage(system_prompt="system", user_prompt="user")
    assert result.content == '{"ok":true}'
    assert result.usage.prompt_tokens == 12
    assert result.usage.completion_tokens == 8
    assert result.usage.estimated is False
    assert seen["url"] == "http://127.0.0.1:11434/api/chat"
    assert seen["payload"]["think"] is False
    assert seen["payload"]["stream"] is False
    assert seen["payload"]["options"]["num_predict"] == 250
    assert "Authorization" not in str(seen)
    assert seen["timeout"] <= 14
    assert budget.snapshot().calls == 1


@pytest.mark.parametrize("url", [
    "https://api.remote.example",
    "http://192.168.1.10:11434",
    "http://10.0.0.2:11434",
    "http://127.0.0.1.evil.example:11434",
    "http://localhost:11434/extra",
    "http://user:pass@127.0.0.1:11434",
    "http://localhost:11434?token=x",
])
def test_native_ollama_never_accepts_non_loopback_urls(url):
    with pytest.raises(ValueError, match="loopback"):
        LocalOllamaClient(model="m", base_url=url)


def test_native_ollama_unavailable_endpoint_fails_closed():
    def opener(*_, **__):
        raise URLError("connection refused")

    client = LocalOllamaClient(model="m", opener=opener)
    with pytest.raises(LLMProviderError, match="URLError"):
        client.complete(system_prompt="s", user_prompt="u")


def test_native_ollama_empty_output_rejected():
    client = LocalOllamaClient(
        model="m", opener=lambda *_a, **_kw: FakeResponse({"message": {"content": " "}})
    )
    with pytest.raises(LLMProviderError, match="empty"):
        client.complete(system_prompt="s", user_prompt="u")


def test_native_ollama_accepts_role_json_schema():
    seen = {}
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}

    def opener(req, timeout):
        seen.update(json.loads(req.data))
        return FakeResponse({"message": {"content": '{"ok":true}'}, "prompt_eval_count": 5, "eval_count": 5})

    client = LocalOllamaClient(model="local-role", response_schema=schema, opener=opener)
    assert client.complete(system_prompt="json", user_prompt="go") == '{"ok":true}'
    assert seen["format"] == schema
    assert seen["think"] is False


def test_native_ollama_uses_graph_schema_only_for_decomposer_prompts():
    from kaldrax.ollama import TASK_GRAPH_SCHEMA
    seen = []

    def opener(req, timeout):
        message = json.loads(req.data)
        seen.append(message)
        if "format" in message:
            return FakeResponse({"message": {"content": '{"tasks":[]}'}})
        return FakeResponse({"message": {"content": "Review the source and tests."}})

    client = LocalOllamaClient(model="planner", opener=opener)
    assert client.complete(
        system_prompt="You are KALDRAX's repository planning agent.",
        user_prompt="Plan.",
    ) == "Review the source and tests."
    assert client.complete(
        system_prompt="You are KALDRAX's dependency-aware task decomposition planner.",
        user_prompt="Decompose.",
    ) == '{"tasks":[]}'
    assert "format" not in seen[0]
    assert seen[1]["format"] == TASK_GRAPH_SCHEMA



def test_local_builder_schema_is_not_forced_on_orchestration_worker_prose():
    from kaldrax.live_validation import _LOCAL_ROLE_SCHEMAS
    seen = []

    def opener(req, timeout):
        seen.append(json.loads(req.data))
        return FakeResponse({"message": {"content": "work completed"}})

    client = LocalOllamaClient(
        model="builder", response_schema=_LOCAL_ROLE_SCHEMAS["builder"], opener=opener,
    )
    assert client.complete(
        system_prompt="You are a focused KALDRAX implementation worker.",
        user_prompt="Produce a task result.",
    ) == "work completed"
    assert "format" not in seen[-1]

    client.complete(
        system_prompt="You are KALDRAX's repository implementation agent.",
        user_prompt="Produce a structured source edit.",
    )
    assert seen[-1]["format"] == _LOCAL_ROLE_SCHEMAS["builder"]



def test_local_builder_schema_requires_function_body_for_single_scoped_target():
    from kaldrax.live_validation import _LOCAL_ROLE_SCHEMAS
    received = []

    def opener(req, timeout):
        received.append(json.loads(req.data))
        return FakeResponse({"message": {"content": json.dumps({
            "summary": "Fix the function",
            "function_body_edits": [{"path": "src/operations.py",
                                     "symbol": "subtract",
                                     "body": "    return left - right\n"}],
        })}})

    client = LocalOllamaClient(
        model="local-builder",
        response_schema=_LOCAL_ROLE_SCHEMAS["builder"],
        opener=opener,
    )
    payload = {
        "edit_mode": "python-function-body",
        "function_target": {"path": "src/operations.py", "symbol": "subtract"},
    }
    result = client.complete(
        system_prompt="You are KALDRAX's repository implementation agent.",
        user_prompt=json.dumps(payload),
    )
    assert "function_body_edits" in json.loads(result)
    schema = received[0]["format"]
    assert schema["required"] == ["summary", "function_body_edits"]
    assert schema["additionalProperties"] is False
    assert "edits" not in schema["properties"]
    body = schema["properties"]["function_body_edits"]
    assert body["minItems"] == 1 and body["maxItems"] == 1
    assert body["items"]["properties"]["path"]["enum"] == ["src/operations.py"]
    assert body["items"]["properties"]["symbol"]["enum"] == ["subtract"]


@pytest.mark.parametrize("role,expected", [
    ("planner", 4096), ("builder", 8192),
    ("reviewer", 4096), ("evaluator", 4096),
])
def test_local_context_role_defaults_preserve_full_prompt(role, expected):
    seen = {}
    def opener(req, timeout):
        seen.update(json.loads(req.data))
        return FakeResponse({"message": {"content": "ok"}})
    client = LocalOllamaClient(model="m", role=role, opener=opener, max_tokens=512)
    source = "def greet():\n    return 'hello'\n"
    client.complete(system_prompt="inspect", user_prompt=source)
    assert seen["options"]["num_ctx"] == expected
    assert seen["options"]["num_predict"] == 512
    assert seen["messages"][1]["content"] == source


def test_local_context_grows_for_full_unicode_source():
    seen = {}
    def opener(req, timeout):
        seen.update(json.loads(req.data))
        return FakeResponse({"message": {"content": "ok"}})
    source = "é" * 6000
    client = LocalOllamaClient(model="m", role="builder", opener=opener, max_tokens=1000)
    client.complete(system_prompt="inspect", user_prompt=source)
    assert seen["options"]["num_ctx"] == 16384
    assert seen["messages"][1]["content"] == source


def test_oversized_context_rejected_before_provider_or_budget():
    budget = RunBudget(max_calls=1)
    def opener(*args, **kwargs):
        pytest.fail("oversized prompt must not reach provider")
    client = LocalOllamaClient(model="m", role="evaluator", opener=opener, budget=budget)
    with pytest.raises(LLMProviderError, match="evaluator context limit exceeded"):
        client.complete(system_prompt="inspect", user_prompt="x" * 16000)
    assert budget.snapshot().calls == 0


def test_invalid_local_context_role_rejected():
    with pytest.raises(ValueError, match="unknown local Ollama role"):
        LocalOllamaClient(model="m", role="unknown")
