import pytest

from yoraito_core.aiboundary import (
    Boundary,
    BudgetExceeded,
    ModelNotAllowed,
    Policy,
    ProviderNotAllowed,
    TokenLimitExceeded,
)
from yoraito_core.llm import ChatMessage


def test_provider_and_model():
    boundary = Boundary(Policy(allowed_providers=frozenset({"openai"}), allowed_models=frozenset({"gpt"})))
    boundary.check_provider("openai")
    boundary.check_model("gpt")
    with pytest.raises(ProviderNotAllowed):
        boundary.check_provider("anthropic")
    with pytest.raises(ModelNotAllowed):
        boundary.check_model("other")


def test_tokens_and_budget():
    boundary = Boundary(Policy(max_tokens=10, max_cost_usd=1.0))
    boundary.check_tokens(10)
    with pytest.raises(TokenLimitExceeded):
        boundary.check_tokens(11)
    boundary.add_cost(0.4)
    assert boundary.remaining_usd == 0.6
    with pytest.raises(BudgetExceeded):
        boundary.add_cost(0.7)


def test_redaction():
    boundary = Boundary(Policy())
    message = ChatMessage(role="user", content="email ana@example.com")
    redacted = boundary.redact_messages([message])[0]
    assert "ana@example.com" not in redacted.content
    assert boundary.redact_payload({"api_key": "abcd1234"}) == {"api_key": "abcd1234"}
    assert "abcd1234" not in boundary.redact_text("api_key=abcd1234")
    off = Boundary(Policy(redact=False))
    assert off.redact_text("ana@example.com") == "ana@example.com"
