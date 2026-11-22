"""The rules around a model call: which provider, which model, how much, and what may leave.

This is the vendor-neutral half of the governance layer in the paid close. The organisation tables,
per-user controls and HTTP interception stay there. What moves here is the part every tool needs:
an allowlist, a token and spend ceiling, and redaction before a request leaves the process.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping

from .redact import redact_text


class PolicyError(PermissionError):
    pass


class ProviderNotAllowed(PolicyError):
    pass


class ModelNotAllowed(PolicyError):
    pass


class TokenLimitExceeded(PolicyError):
    pass


class BudgetExceeded(PolicyError):
    pass


@dataclass(frozen=True)
class Policy:
    allowed_providers: frozenset[str] = field(default_factory=lambda: frozenset({"openai", "anthropic", "ollama", "openai-compatible"}))
    allowed_models: frozenset[str] | None = None
    max_tokens: int = 4096
    max_cost_usd: float | None = None
    redact: bool = True


class Boundary:
    def __init__(self, policy: Policy | None = None, spent_usd: float = 0.0) -> None:
        self.policy = policy or Policy()
        self.spent_usd = float(spent_usd or 0.0)

    def check_provider(self, provider: str) -> None:
        if provider not in self.policy.allowed_providers:
            raise ProviderNotAllowed(f"provider not allowed: {provider}")

    def check_model(self, model: str) -> None:
        if self.policy.allowed_models is not None and model not in self.policy.allowed_models:
            raise ModelNotAllowed(f"model not allowed: {model}")

    def check_tokens(self, tokens: int) -> None:
        if tokens and tokens > self.policy.max_tokens:
            raise TokenLimitExceeded(f"{tokens} tokens requested; limit is {self.policy.max_tokens}")

    def add_cost(self, cost_usd: float) -> None:
        self.spent_usd = round(self.spent_usd + float(cost_usd or 0), 8)
        if self.policy.max_cost_usd is not None and self.spent_usd > self.policy.max_cost_usd:
            raise BudgetExceeded(f"spent {self.spent_usd:.4f} USD; limit is {self.policy.max_cost_usd:.4f}")

    @property
    def remaining_usd(self) -> float | None:
        if self.policy.max_cost_usd is None:
            return None
        return round(self.policy.max_cost_usd - self.spent_usd, 8)

    def redact_text(self, text: str | None) -> str | None:
        return redact_text(text) if self.policy.redact else text

    def redact_messages(self, messages: Iterable[Any]) -> list[Any]:
        if not self.policy.redact:
            return list(messages)
        out = []
        for message in messages:
            if hasattr(message, "content"):
                out.append(replace(message, content=self.redact_text(message.content)))
            elif isinstance(message, Mapping):
                copy = dict(message)
                copy["content"] = self.redact_text(copy.get("content"))
                out.append(copy)
            else:
                out.append(message)
        return out

    def redact_payload(self, payload: Any) -> Any:
        if not self.policy.redact:
            return payload
        if isinstance(payload, str):
            return self.redact_text(payload)
        if isinstance(payload, Mapping):
            return {k: self.redact_payload(v) for k, v in payload.items()}
        if isinstance(payload, (list, tuple)):
            return [self.redact_payload(v) for v in payload]
        return payload
