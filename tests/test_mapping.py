from yoraito_core.mapping import categories_of, resolve_mappings, suggest_mapping


def test_precedence():
    standard = {"1000": "Cash", "1100": "Accounts receivable", "4000": "Revenue"}
    entity = {"1000": "1000", "1200": "1100"}
    client = {"1200": "4000"}
    resolved = resolve_mappings([("standard", standard), ("entity", entity), ("client", client)],
                                categories={"1000": "Assets", "1100": "Assets", "4000": "Revenue"})
    assert resolved["1200"].standard_account == "4000"
    assert resolved["1200"].layer == "client"
    assert resolved["1000"].category == "Assets"
    assert categories_of(resolved)["Assets"] == {"1000"}


def test_suggestions():
    standard = {"1000": "Cash", "1100": "Accounts receivable", "4000": "Revenue", "5000": "Cost of sales"}
    assert suggest_mapping("1000", "Cash", standard)[:2] == ("1000", 1.0)
    assert suggest_mapping("9999", "Accounts Receivable", standard)[:2] == ("1100", 0.99)
    code, score, reason = suggest_mapping("9999", "Revenu", standard, threshold=0.5)
    assert code == "4000" and reason == "similar name"
    assert suggest_mapping("9999", "Zzzz", standard, threshold=0.9)[0] is None
