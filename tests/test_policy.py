from yoraito_core.policy import parse_skill_markdown, to_auditor_rules

SAMPLE = '''# Skill: Revenue Close

## Classification Rules
- If status = "DELIVERED" -> category = "recognized"
- If status = "UNRELIVERED" -> category = "deferred"

## Actions
1. classify - Classify each transaction
2. calculate - Compute the amounts

## Validation Rules
- Total recognized must not exceed 100000
- amount must be between 0 and 1000
- reference is required

## Output Schema
```json
{"summary": {"recognized": 0}}
```

## Review Points
- Check any item over 50000
'''


def test_parse_sections():
    policy = parse_skill_markdown(SAMPLE)
    assert policy["skill_name"] == "Revenue Close"
    assert len(policy["classification_rules"]) == 2
    assert policy["classification_rules"][0]["condition"] == {"field": "status", "operator": "=", "value": "DELIVERED"}
    assert policy["classification_rules"][0]["result"] == {"field": "category", "value": "recognized"}
    assert [a["name"] for a in policy["actions"]] == ["classify", "calculate"]
    assert len(policy["validation_rules"]) == 3
    assert policy["output_schema"]["summary"]["recognized"] == 0
    assert policy["review_points"][0]["text"].startswith("Check")


def test_to_auditor_rules():
    rules = to_auditor_rules(parse_skill_markdown(SAMPLE))
    assert any(r["type"] == "range" and r["field"] == "amount" for r in rules)
    assert any(r["type"] == "completeness" and r["field"] == "reference" for r in rules)


def test_empty():
    policy = parse_skill_markdown("")
    assert policy["classification_rules"] == []
    assert policy["instructions"] == ""


def test_backward_compatible_import():
    from yoraito_core.policy import parse_skill_markdown as legacy
    assert legacy("# Skill: X\n").get("skill_name") == "X"
