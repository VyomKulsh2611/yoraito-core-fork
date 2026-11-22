"""Deterministic checks on tabular data.

No model, no inference. A rule either passes or reports the row that failed it. This is the layer
that catches a bad extraction before anything reaches a ledger, and the layer an auditor can read.

Ported from the deterministic auditor in the paid close, with pandas removed so core stays light.
Rows are plain dictionaries; the caller decides how they were produced.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

DEFAULT_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y")


def _number(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    text = str(value).strip().replace(",", "").replace("$", "")
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _is_date(value: Any, formats: Iterable[str]) -> bool:
    if isinstance(value, (date, datetime)):
        return True
    if not isinstance(value, str) or not value.strip():
        return False
    for fmt in formats:
        try:
            datetime.strptime(value.strip(), fmt)
            return True
        except ValueError:
            continue
    return False


_CHECKS = {}


def register_check(kind: str, function) -> None:
    """Register a custom rule type.

    ``function(rows, rule, parameters, fields) -> list[Finding]``. The engine still handles the
    severities and the summary, so a product check is a few lines, not a fork.
    """
    _CHECKS[kind] = function


@dataclass
class Finding:
    row: int | str
    field: str
    value: Any
    rule: str
    message: str
    action: str = "flag"


@dataclass
class AuditResult:
    passed: bool = True
    violations: list[Finding] = field(default_factory=list)
    warnings: list[Finding] = field(default_factory=list)
    summary: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "violations": [asdict(v) for v in self.violations],
            "warnings": [asdict(w) for w in self.warnings],
            "summary": self.summary,
        }


def _finding(rule: dict, row: int | str, field_name: str, value: Any, message: str) -> Finding:
    return Finding(
        row=row,
        field=field_name,
        value=value,
        rule=rule.get("name") or rule.get("type", "rule"),
        message=rule.get("error_message") or message,
        action=rule.get("action_on_fail", "flag"),
    )


def audit(rows: list[dict], rules: list[dict]) -> AuditResult:
    result = AuditResult()
    if not rows:
        result.summary = {"total_checked": 0, "passed": 0, "failed": 0, "warnings": 0}
        return result
    if not rules:
        result.summary = {"total_checked": len(rows), "passed": len(rows), "failed": 0, "warnings": 0}
        return result

    for rule in rules:
        kind = rule.get("type", "")
        fields = rule.get("fields") or ([rule["field"]] if rule.get("field") else [])
        params = rule.get("parameters", {}) or {}
        if kind in _CHECKS:
            try:
                findings = _CHECKS[kind](rows, rule, params, fields)
                for finding in findings:
                    if finding.action == "flag" and rule.get("action_on_fail"):
                        finding.action = rule["action_on_fail"]
                result.violations.extend(findings)
            except Exception as error:
                result.violations.append(Finding(row="RULE_ERROR", field=", ".join(fields), value=None,
                                                 rule=rule.get("name") or kind,
                                                 message=f"rule error: {error}", action="reject"))
            continue
        try:
            if kind == "completeness":
                for index, row in enumerate(rows):
                    for name in fields:
                        if row.get(name) in (None, "", [], {}):
                            result.violations.append(_finding(rule, index, name, row.get(name), f"{name} is required"))
            elif kind == "range":
                low, high = _number(params.get("min")), _number(params.get("max"))
                for index, row in enumerate(rows):
                    for name in fields:
                        value = _number(row.get(name))
                        if value is None:
                            result.violations.append(_finding(rule, index, name, row.get(name), f"{name} is not a number"))
                        elif (low is not None and value < low) or (high is not None and value > high):
                            result.violations.append(_finding(rule, index, name, row.get(name), f"{name} is outside {low} to {high}"))
            elif kind == "pattern":
                pattern = re.compile(params.get("pattern", ""))
                for index, row in enumerate(rows):
                    for name in fields:
                        value = row.get(name)
                        if value not in (None, "") and not pattern.search(str(value)):
                            result.violations.append(_finding(rule, index, name, value, f"{name} does not match {pattern.pattern}"))
            elif kind == "duplicates":
                seen: dict[Any, int] = {}
                for index, row in enumerate(rows):
                    key = tuple(row.get(name) for name in fields)
                    if any(part in (None, "") for part in key):
                        continue
                    if key in seen:
                        result.violations.append(_finding(rule, index, ",".join(fields), key, f"duplicate of row {seen[key]}"))
                    else:
                        seen[key] = index
            elif kind == "date_valid":
                formats = tuple(params.get("formats") or DEFAULT_DATE_FORMATS)
                for index, row in enumerate(rows):
                    for name in fields:
                        value = row.get(name)
                        if value not in (None, "") and not _is_date(value, formats):
                            result.violations.append(_finding(rule, index, name, value, f"{name} is not a valid date"))
            elif kind == "sum":
                for name in fields:
                    total = sum((_number(row.get(name)) or Decimal("0") for row in rows), Decimal("0"))
                    expected = _number(params.get("expected"))
                    tolerance = _number(params.get("tolerance")) or Decimal("0.01")
                    if expected is not None and abs(total - expected) > tolerance:
                        result.violations.append(_finding(rule, "TOTAL", name, str(total), f"sum is {total}, expected {expected}"))
            elif kind == "sum_match":
                left = params.get("left") or fields
                right = params.get("right") or []
                tolerance = _number(params.get("tolerance")) or Decimal("0.01")
                for index, row in enumerate(rows):
                    left_total = sum((_number(row.get(name)) or Decimal("0") for name in left), Decimal("0"))
                    right_total = sum((_number(row.get(name)) or Decimal("0") for name in right), Decimal("0"))
                    if abs(left_total - right_total) > tolerance:
                        result.violations.append(_finding(rule, index, ",".join(left) + " vs " + ",".join(right),
                                                          f"{left_total} vs {right_total}", "row does not balance"))
            else:
                result.warnings.append(Finding(row="RULE", field=", ".join(fields), value=None,
                                               rule=rule.get("name") or kind, message=f"unknown rule type: {kind}", action="flag"))
        except Exception as error:  # a bad rule must not stop the others
            result.violations.append(Finding(row="RULE_ERROR", field=", ".join(fields), value=None,
                                             rule=rule.get("name") or kind,
                                             message=f"rule error: {error}", action="reject"))

    flagged = [v for v in result.violations if v.action == "flag"]
    result.violations = [v for v in result.violations if v.action != "flag"]
    result.warnings.extend(flagged)
    result.passed = not result.violations
    result.summary = {
        "total_checked": len(rows),
        "passed": len(rows) - len({v.row for v in result.violations if isinstance(v.row, int)}),
        "failed": len(result.violations),
        "warnings": len(result.warnings),
    }
    return result


_AMOUNT_COL = re.compile(r"(?:^|_)(amount|line_amount|total_amount|charge|line_total)(?:$|_)", re.IGNORECASE)
_QTY_COL = re.compile(r"(?:^|_)(hours?|qty|quantity|units?|count)(?:$|_|s$)", re.IGNORECASE)


def _first_column(columns: Iterable[str], pattern: re.Pattern) -> str | None:
    for name in columns:
        if pattern.search(str(name)):
            return name
    return None


def silent_zero_rows(rows: list[dict], amount_column: str | None = None,
                     quantity_column: str | None = None) -> list[dict]:
    """Rows with a positive quantity and a zero or missing amount.

    This is the invoice failure that looks like a valid zero: hours worked, rate not matched, amount
    quietly set to 0. Summary rows and genuinely zero-quantity rows are not flagged.
    """
    if not rows:
        return []
    columns = list(rows[0].keys())
    amount_column = amount_column or _first_column(columns, _AMOUNT_COL)
    quantity_column = quantity_column or _first_column(columns, _QTY_COL)
    if not amount_column or not quantity_column:
        return []
    flagged = []
    for row in rows:
        quantity = _number(row.get(quantity_column))
        amount = _number(row.get(amount_column))
        if quantity is not None and quantity > 0 and (amount is None or amount == 0):
            flagged.append(row)
    return flagged
