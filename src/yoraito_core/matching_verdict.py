"""Did a row that claims to be matched actually match?

A reconciliation can report "Matched" on every row while no row carries records from both sides.
That happens when two tables are stacked instead of joined. The source data is then wrong in the
worst way: it looks complete.

The test here is provenance, not values. A matched row must carry a real value from at least one
column that is exclusive to each side. Shared columns prove nothing.

Works on plain dictionaries. A DataFrame is accepted through ``to_dict("records")``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

MATCH_VERDICT_COLUMNS: tuple[str, ...] = (
    "match_status", "match_type", "match_result", "recon_status", "reconciliation_status",
)
_NEGATIONS = ("un", "no ", "no-", "no_", "non", "only", "miss", "without")
MIN_EXCLUSIVE_COLUMNS = 2
MIN_MATCHED_ROWS = 5


def verdict_column(columns: Iterable[str]) -> str | None:
    present = {str(c) for c in columns}
    return next((name for name in MATCH_VERDICT_COLUMNS if name in present), None)


def looks_matched(value: Any) -> bool:
    text = str(value).strip().lower()
    if "match" not in text:
        return False
    prefix = text.split("match", 1)[0]
    return not any(negation in prefix for negation in _NEGATIONS)


def exclusive_sides(sides: Mapping[str, Iterable[str]]
                    ) -> tuple[str, set[str], str, set[str]] | None:
    named = {name: {str(c) for c in cols} for name, cols in (sides or {}).items()}
    named = {name: cols for name, cols in named.items() if cols}
    best = None
    for a in sorted(named):
        for b in sorted(named):
            if a >= b:
                continue
            a_only, b_only = named[a] - named[b], named[b] - named[a]
            if len(a_only) < MIN_EXCLUSIVE_COLUMNS or len(b_only) < MIN_EXCLUSIVE_COLUMNS:
                continue
            if best is None or len(a_only | b_only) > len(best[2] | best[3]):
                best = (a, a_only, b, b_only)
    return best


def _present(row: Mapping[str, Any], columns: Iterable[str]) -> bool:
    return any(row.get(name) is not None and str(row.get(name)).strip() != "" for name in columns)


def count_one_sided(rows: list[Mapping[str, Any]], verdict: str, a_only: set[str],
                    b_only: set[str], min_rows: int = MIN_MATCHED_ROWS) -> tuple[int, int]:
    matched = [row for row in rows if looks_matched(row.get(verdict))]
    if len(matched) < min_rows:
        return 0, len(matched)
    one_sided = sum(1 for row in matched if not (_present(row, a_only) and _present(row, b_only)))
    return one_sided, len(matched)


@dataclass
class MatchClaim:
    verdict: str
    sides: tuple[str, str]
    matched: int
    one_sided: int
    ok: bool
    message: str = ""
    instruction: str = ""


def check_match_claim(rows: list[Mapping[str, Any]], sides: Mapping[str, Iterable[str]],
                      min_rows: int = MIN_MATCHED_ROWS) -> MatchClaim | None:
    """None when there is nothing to judge. Otherwise the claim and whether it holds."""
    if not rows:
        return None
    verdict = verdict_column(rows[0].keys())
    pair = exclusive_sides(sides)
    if not verdict or not pair:
        return None
    a_name, a_only, b_name, b_only = pair
    one_sided, matched = count_one_sided(rows, verdict, a_only, b_only, min_rows)
    if matched < min_rows:
        return None
    ok = one_sided == 0
    message = "" if ok else describe(one_sided, matched, a_name, b_name, verdict)
    instruction = "" if ok else unjoined_instruction(rows, verdict, a_name, a_only, b_name, b_only)
    return MatchClaim(verdict, (a_name, b_name), matched, one_sided, ok, message, instruction)


def describe(one_sided: int, total: int, a_name: str, b_name: str, verdict: str) -> str:
    return (f"{one_sided} of {total} rows marked '{verdict}' as matched carry data from only one side "
            f"of the reconciliation ({a_name} / {b_name}). A matched row must carry a record from both, "
            f"so these rows did not match anything. Treat the sheet as unreconciled.")


def unjoined_instruction(rows: list[Mapping[str, Any]], verdict: str, a_name: str,
                         a_only: set[str], b_name: str, b_only: set[str]) -> str:
    matched = [row for row in rows if looks_matched(row.get(verdict))]
    two_sided = sum(1 for row in matched if _present(row, a_only) and _present(row, b_only))
    if not matched or two_sided:
        return ""
    return (f"Not one of the rows marked '{verdict}' ({len(matched)} rows) carries data from both "
            f"{a_name} and {b_name}. The two tables were stacked, not joined. Join {a_name} to "
            f"{b_name} on the key that identifies the same record, then derive '{verdict}' from "
            f"whether the join found a partner.")
