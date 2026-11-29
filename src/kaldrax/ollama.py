"""Loopback-only native Ollama adapter with disabled thinking and shared run budgets."""
from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .budgets import BudgetReservation, RunBudget
from .llm import ChatCompletion, ChatUsage, LLMProviderError

_MAX_RESPONSE_BYTES = 4 * 1024 * 1024
# (minimum allocation, maximum allocation), in tokens. Size each request
# from its full UTF-8 input plus output allowance and chat-template headroom.
_CONTEXT_LIMITS = {
    "planner": (4096, 32768),
    "builder": (8192, 32768),
    "reviewer": (4096, 32768),
    "evaluator": (4096, 16384),
    "default": (4096, 32768),
}
_CONTEXT_HEADROOM = 1024


def _context_window(role: str, prompt_bytes: int, output_tokens: int) -> int:
    floor, ceiling = _CONTEXT_LIMITS[role]
    # A byte-per-token estimate is intentionally conservative. Never truncate
    # source or acceptance evidence to fit a smaller context.
    required = prompt_bytes + output_tokens + _CONTEXT_HEADROOM
    if required > ceiling:
        raise LLMProviderError(
            f"Local Ollama {role} context limit exceeded "
            f"(estimated {required} tokens, limit {ceiling}); narrow task scope "
            "or split the task without dropping required evidence"
        )
    return max(floor, 1 << (required - 1).bit_length())

# Constrain only graph-planning prompts. Ordinary engineering planning remains
# free-form prose and should not be forced into a graph object.
TASK_GRAPH_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "tasks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "description": {"type": "string"},
                    "phase": {"type": "string"},
                    "depends_on": {"type": "array", "items": {"type": "string"}},
                    "acceptance_criteria": {"type": "array", "items": {"type": "string"}},
                    "file_scope": {"type": "array", "items": {"type": "string"}},
                },
                "required": [
                    "id", "description", "phase", "depends_on",
                    "acceptance_criteria", "file_scope",
                ],
            },
        },
    },
    "required": ["tasks"],
}


class LocalOllamaClient:
    """No credential or remote transport is permitted for this local provider."""

    def __init__(
        self,
        *,
        model: str,
        base_url: str = "http://127.0.0.1:11434",
        timeout: float = 60.0,
        max_tokens: int = 2048,
        response_schema: dict[str, object] | None = None,
        budget: RunBudget | None = None,
        role: str = "default",
        opener=urlopen,
    ) -> None:
        parsed = urlsplit(base_url)
        if (
            parsed.scheme != "http"
            or parsed.hostname not in {"127.0.0.1", "::1", "localhost"}
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise ValueError("native Ollama endpoint must use HTTP loopback without credentials or paths")
        if not isinstance(model, str) or not model.strip():
            raise ValueError("model must not be empty")
        if timeout <= 0 or max_tokens < 1:
            raise ValueError("timeout and max_tokens must be positive")
        if role not in _CONTEXT_LIMITS:
            raise ValueError("unknown local Ollama role")
        self.role = role
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_tokens = max_tokens
        if response_schema is not None:
            if not isinstance(response_schema, dict) or len(json.dumps(response_schema)) > 10000:
                raise ValueError("local response schema must be a bounded JSON object")
        self.response_schema = response_schema
        self.budget = budget
        self._opener = opener

    def complete(self, *, system_prompt: str, user_prompt: str) -> str:
        return self.complete_with_usage(system_prompt=system_prompt, user_prompt=user_prompt).content

    def complete_with_usage(self, *, system_prompt: str, user_prompt: str) -> ChatCompletion:
        prompt_bytes = len((system_prompt + user_prompt).encode("utf-8"))
        # Check before reserving shared budget or making a network request.
        context = _context_window(self.role, prompt_bytes, self.max_tokens)
        reservation: BudgetReservation | None = None
        tokens = self.max_tokens
        timeout = self.timeout
        if self.budget is not None:
            reservation = self.budget.reserve(prompt_bytes, tokens)
            tokens = reservation.output_tokens_reserved
            timeout = min(self.timeout, self.budget.remaining_seconds())

        message = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "think": False,
            "stream": False,
            "options": {"num_predict": tokens, "num_ctx": context},
        }
        schema = self.response_schema
        if schema is not None:
            properties = schema.get("properties", {})
            # A model may serve several agent roles. Do not force repository
            # patch JSON on graph workers, prose planners, or unrelated callers.
            if "edits" in properties and "repository implementation agent" not in system_prompt:
                schema = None
            elif "approved" in properties and not any(
                marker in system_prompt
                for marker in ("independent repository reviewer", "independent final reviewer")
            ):
                schema = None
            elif "criteria" in properties and "independent acceptance evaluator" not in system_prompt:
                schema = None
        if schema is None and "dependency-aware task decomposition planner" in system_prompt:
            schema = TASK_GRAPH_SCHEMA
        if (
            schema is not None
            and "repository implementation agent" in system_prompt
            and "function_body_edits" in schema.get("properties", {})
        ):
            try:
                prompt_contract = json.loads(user_prompt)
            except (ValueError, TypeError):
                prompt_contract = {}
            if (
                isinstance(prompt_contract, dict)
                and prompt_contract.get("edit_mode") == "python-function-body"
                and isinstance(prompt_contract.get("function_target"), dict)
            ):
                properties = schema["properties"]
                target = prompt_contract["function_target"]
                if (
                    isinstance(target.get("path"), str) and target["path"]
                    and isinstance(target.get("symbol"), str) and target["symbol"]
                ):
                    body_property = properties["function_body_edits"]
                    body_item = body_property["items"]
                    schema = {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "summary": properties["summary"],
                            "function_body_edits": {
                                "type": "array",
                                "minItems": 1,
                                "maxItems": 1,
                                "items": {
                                    "type": "object",
                                    "additionalProperties": False,
                                    "properties": {
                                        "path": {"type": "string", "enum": [target["path"]]},
                                        "symbol": {"type": "string", "enum": [target["symbol"]]},
                                        "body": body_item["properties"]["body"],
                                    },
                                    "required": ["path", "symbol", "body"],
                                },
                            },
                        },
                        "required": ["summary", "function_body_edits"],
                    }
        if schema is not None:
            message["format"] = schema
        payload = json.dumps(message).encode("utf-8")
        request = Request(
            self.base_url + "/api/chat",
            data=payload,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with self._opener(request, timeout=timeout) as response:
                raw = response.read(_MAX_RESPONSE_BYTES + 1)
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            if reservation is not None:
                self.budget.record_failed_request(reservation)
            code = f"HTTP {exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__
            raise LLMProviderError(f"Local Ollama request failed: {code}") from None
        except Exception as exc:
            if reservation is not None:
                self.budget.record_failed_request(reservation)
            raise LLMProviderError(f"Local Ollama request failed: {type(exc).__name__}") from None

        if len(raw) > _MAX_RESPONSE_BYTES:
            if reservation is not None:
                self.budget.record_failed_request(reservation)
            raise LLMProviderError("Local Ollama response exceeded the 4 MiB limit")
        try:
            data = json.loads(raw.decode("utf-8"))
            content = data["message"]["content"]
        except (UnicodeError, ValueError, KeyError, TypeError):
            if reservation is not None:
                self.budget.record_failed_request(reservation)
            raise LLMProviderError("Local Ollama returned an invalid response") from None
        if not isinstance(content, str) or not content.strip():
            if reservation is not None:
                self.budget.record_failed_request(reservation)
            raise LLMProviderError("Local Ollama returned empty output")

        input_tokens, output_tokens = data.get("prompt_eval_count"), data.get("eval_count")
        valid_usage = all(
            isinstance(value, int) and not isinstance(value, bool) and value >= 0
            for value in (input_tokens, output_tokens)
        )
        if self.budget is not None and reservation is not None:
            self.budget.settle(
                reservation,
                prompt_tokens=input_tokens if valid_usage else None,
                completion_tokens=output_tokens if valid_usage else None,
                completion_bytes=len(content.encode("utf-8")),
            )
        if not valid_usage:
            input_tokens, output_tokens = prompt_bytes, len(content.encode("utf-8"))
        return ChatCompletion(
            content.strip(),
            ChatUsage(input_tokens, output_tokens, input_tokens + output_tokens, estimated=not valid_usage),
        )
