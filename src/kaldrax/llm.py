"""Small OpenAI-compatible chat-completions client using the standard library."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Callable, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .budgets import BudgetExceeded, BudgetReservation, RunBudget

_MAX_RESPONSE_BYTES = 4 * 1024 * 1024

_LOOPBACK_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1"})


def _is_allowed_base_url(url: str) -> bool:
    """HTTPS is always allowed; plain http only for loopback hosts (local providers).

    Credentials, query strings, and fragments are rejected for every scheme.
    """
    parsed = urlsplit(url)
    if not parsed.hostname:
        return False
    if parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment:
        return False
    if parsed.scheme == "https":
        return True
    if parsed.scheme == "http":
        return parsed.hostname.lower() in _LOOPBACK_HOSTNAMES
    return False


class ChatClient(Protocol):
    def complete(self, *, system_prompt: str, user_prompt: str) -> str:
        """Return one text completion for the supplied messages."""


@dataclass(frozen=True)
class ChatUsage:
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated: bool = False


@dataclass(frozen=True)
class ChatCompletion:
    content: str
    usage: ChatUsage


class LLMProviderError(RuntimeError):
    """A provider request failed or returned an unusable response."""


class OpenAICompatibleClient:
    """Minimal chat-completions adapter; no provider SDK is required."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str = "https://api.openai.com/v1",
        timeout: float = 60.0,
        max_tokens: int = 2048,
        token_parameter: str = "max_completion_tokens",
        opener: Callable[..., object] = urlopen,
        budget: RunBudget | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("api_key must not be empty")
        if not model.strip():
            raise ValueError("model must not be empty")
        parsed = urlsplit(base_url)
        if not _is_allowed_base_url(base_url):
            raise ValueError(
                "base_url must be an HTTPS URL (or http on a loopback host such as "
                "localhost) without credentials, query, or fragment"
            )
        if timeout <= 0:
            raise ValueError("timeout must be greater than zero")
        if max_tokens < 1:
            raise ValueError("max_tokens must be at least 1")
        if token_parameter not in {"max_completion_tokens", "max_tokens"}:
            raise ValueError("token_parameter must be max_completion_tokens or max_tokens")
        self._api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.token_parameter = token_parameter
        self._opener = opener
        self.budget = budget

    def complete(self, *, system_prompt: str, user_prompt: str) -> str:
        return self.complete_with_usage(
            system_prompt=system_prompt, user_prompt=user_prompt
        ).content

    def complete_with_usage(
        self, *, system_prompt: str, user_prompt: str
    ) -> ChatCompletion:
        prompt_bytes = len((system_prompt + user_prompt).encode("utf-8"))
        reservation: BudgetReservation | None = None
        requested_output_tokens = self.max_tokens
        request_timeout = self.timeout
        if self.budget is not None:
            reservation = self.budget.reserve(prompt_bytes, self.max_tokens)
            requested_output_tokens = reservation.output_tokens_reserved
            remaining_seconds = self.budget.remaining_seconds()
            if remaining_seconds <= 0:
                self.budget.record_failed_request(reservation)
                raise BudgetExceeded("run time budget exhausted")
            request_timeout = min(self.timeout, remaining_seconds)

        payload = json.dumps(
            {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                self.token_parameter: requested_output_tokens,
            }
        ).encode("utf-8")
        request = Request(
            f"{self.base_url}/chat/completions",
            data=payload,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )

        try:
            with self._opener(request, timeout=request_timeout) as response:  # type: ignore[attr-defined]
                raw = response.read(_MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            if reservation is not None:
                self.budget.record_failed_request(reservation)
            detail = exc.read(2048).decode("utf-8", errors="replace")
            detail = detail.replace(self._api_key, "[REDACTED]").strip()
            if len(detail) > 500:
                detail = detail[:500] + "…"
            suffix = f": {detail}" if detail else ""
            raise LLMProviderError(f"Provider returned HTTP {exc.code}{suffix}") from None
        except (TimeoutError, URLError, OSError) as exc:
            if reservation is not None:
                self.budget.record_failed_request(reservation)
            raise LLMProviderError(f"Provider request failed: {type(exc).__name__}") from None
        except Exception as exc:
            if reservation is not None:
                self.budget.record_failed_request(reservation)
            raise LLMProviderError(f"Provider request failed: {type(exc).__name__}") from None

        if len(raw) > _MAX_RESPONSE_BYTES:
            if reservation is not None:
                self.budget.record_failed_request(reservation)
            raise LLMProviderError("Provider response exceeded the 4 MiB safety limit")
        try:
            data = json.loads(raw.decode("utf-8"))
            content = data["choices"][0]["message"]["content"]
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, IndexError, TypeError):
            if reservation is not None:
                self.budget.record_failed_request(reservation)
            raise LLMProviderError("Provider returned an invalid chat-completions response") from None
        if not isinstance(content, str) or not content.strip():
            if reservation is not None:
                self.budget.record_failed_request(reservation)
            raise LLMProviderError("Provider returned an empty or non-text completion")

        raw_usage = data.get("usage")
        usage_is_estimated = not isinstance(raw_usage, dict)
        prompt_tokens = completion_tokens = None
        if isinstance(raw_usage, dict):
            prompt_tokens = raw_usage.get("prompt_tokens")
            completion_tokens = raw_usage.get("completion_tokens")
            if (
                not isinstance(prompt_tokens, int) or isinstance(prompt_tokens, bool)
                or not isinstance(completion_tokens, int) or isinstance(completion_tokens, bool)
                or prompt_tokens < 0 or completion_tokens < 0
            ):
                prompt_tokens = completion_tokens = None
                usage_is_estimated = True

        if self.budget is not None and reservation is not None:
            self.budget.settle(
                reservation,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                completion_bytes=len(content.encode("utf-8")),
            )

        if prompt_tokens is None:
            prompt_tokens = prompt_bytes
        if completion_tokens is None:
            completion_tokens = len(content.encode("utf-8"))
        return ChatCompletion(
            content=content.strip(),
            usage=ChatUsage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
                estimated=usage_is_estimated,
            ),
        )
