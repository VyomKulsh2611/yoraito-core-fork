import json

import pytest

from yoraito_core.prompts import PromptError, PromptLog, PromptTemplate, load_templates


def test_render_and_hash():
    template = PromptTemplate(name="variance", body="Explain {account} for {period}.", version="1.2.0")
    rendered = template.render(account="Travel", period="2026-10")
    assert rendered == "Explain Travel for 2026-10."
    assert template.hash == PromptTemplate(name="x", body=template.body).hash
    assert template.record(rendered)["rendered_hash"] != template.hash


def test_missing_variable():
    with pytest.raises(PromptError):
        PromptTemplate(name="x", body="Hello {name}").render({})


def test_load_shapes(tmp_path):
    path = tmp_path / "prompts.json"
    path.write_text(json.dumps({"prompts": [{"name": "a", "body": "A {x}", "version": "2"}], "b": "B"}), encoding="utf-8")
    templates = load_templates(path)
    assert templates["a"].version == "2"
    assert templates["b"].render(x=1) == "B"
    with pytest.raises(PromptError):
        load_templates([{"name": "a", "body": "1"}, {"name": "a", "body": "2"}])


def test_log_redacts(tmp_path):
    log = PromptLog(tmp_path / "prompts.jsonl")
    template = PromptTemplate(name="variance", body="Explain {account} for {email}")
    entry = log.record(template, template.render(account="Travel", email="ana@example.com"))
    assert "ana@example.com" not in entry["rendered"]
    assert entry["trace_id"] is None or len(entry["trace_id"]) == 32
    rows = log.entries()
    assert len(rows) == 1 and rows[0]["name"] == "variance"
