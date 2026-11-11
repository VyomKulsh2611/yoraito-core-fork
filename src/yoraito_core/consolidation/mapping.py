"""Mapping rules: each member account ("variant GL code") to one standard code.

There is one rule per (member tenant, source account id). A rule is either

* ``suggested``: written by :func:`suggest_mappings`, with a confidence and the
  reason, waiting for a person; or
* ``confirmed``: a person accepted a suggestion (:func:`confirm_rules`) or set
  the code (:func:`set_rule`); ``confirmed_by`` and ``confirmed_at`` say who
  and when.

Rules:

* Suggesting never touches an existing rule, suggested or confirmed. Running
  it again only adds rules for accounts that have none (new accounts).
* A rule may map across classifications (an Asset account to a Revenue code)
  only with ``cross_class_override``; :func:`set_rule` refuses otherwise.
* Consolidation uses confirmed rules. ``include_suggested=True`` lets it use
  suggestions too, for a preview.

:func:`validate_mapping` reports what stands between the mapping and a
consolidation: accounts with a balance and no rule, accounts whose only rule
is an unconfirmed suggestion, rules that cross classifications without the
override, and rules or elimination lines pointing at codes the chart lacks.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal

from ..storage import SnapshotStore
from .chart import StandardChart
from .eliminations import load_eliminations
from .errors import MappingError, MissingDataError
from .group import ConsolidationGroup, load_chart, load_group, now_utc, read_rows, write_rows
from .sources import (
    SourceAccount,
    latest_trial_balance,
    member_trial_balance,
    net,
    normalize_classification,
    source_accounts,
)
from .suggest import suggest_rule

SUGGESTED = "suggested"
CONFIRMED = "confirmed"
ZERO = Decimal(0)


@dataclass(frozen=True)
class MappingRule:
    member_tenant_id: str
    source_system: str
    account_id: str
    account_code: str | None
    account_name: str | None
    account_type: str | None
    account_classification: str | None
    standard_code: str
    status: str
    confidence: float | None = None
    reason: str | None = None
    cross_class_override: bool = False
    created_at: datetime | None = None
    confirmed_by: str | None = None
    confirmed_at: datetime | None = None
    source_ref: str = "yoraito:suggest"

    @property
    def key(self) -> tuple[str, str]:
        return (self.member_tenant_id, self.account_id)

    @property
    def confirmed(self) -> bool:
        return self.status == CONFIRMED

    def to_dict(self) -> dict:
        return {f: getattr(self, f) for f in self.__dataclass_fields__}


# -- storage -------------------------------------------------------------------------------------------


def load_mapping(store: SnapshotStore, group_id: str) -> list[MappingRule]:
    fields = MappingRule.__dataclass_fields__
    return [MappingRule(**{k: v for k, v in row.items() if k in fields})
            for row in read_rows(store, group_id, "coa_mapping")]


def _save(store: SnapshotStore, group_id: str, rules: Iterable[MappingRule], action: str) -> None:
    rows = [{"tenant_id": group_id, **r.to_dict()} for r in sorted(rules, key=lambda r: r.key)]
    write_rows(store, group_id, "coa_mapping", rows, {"action": action})


def _accounts(store: SnapshotStore, group: ConsolidationGroup) -> dict[tuple[str, str], SourceAccount]:
    return {a.key: a for m in group.members for a in source_accounts(store, m.tenant_id)}


def _crosses(account_classification: str | None, chart: StandardChart, code: str) -> bool:
    standard = chart.get(code)
    return bool(account_classification and standard and standard.classification != account_classification)


# -- suggestions ---------------------------------------------------------------------------------------


@dataclass
class SuggestResult:
    added: list[MappingRule] = field(default_factory=list)
    kept: int = 0  # accounts that already had a rule, left as they were
    no_suggestion: list[SourceAccount] = field(default_factory=list)


def suggest_mappings(store: SnapshotStore, group_id: str, now: datetime | None = None) -> SuggestResult:
    """Add a ``suggested`` rule for every member account that has no rule yet."""
    group = load_group(store, group_id)
    chart = load_chart(store, group_id)
    rules = {r.key: r for r in load_mapping(store, group_id)}
    stamp = now_utc(now)
    result = SuggestResult()
    for account in _accounts(store, group).values():
        if account.key in rules:
            result.kept += 1
            continue
        suggestion = suggest_rule(account, chart)
        if suggestion is None:
            result.no_suggestion.append(account)
            continue
        rule = MappingRule(account.tenant_id, account.source_system, account.account_id, account.account_code,
                           account.account_name, account.account_type, account.classification,
                           suggestion.standard_code, SUGGESTED, suggestion.confidence, suggestion.reason,
                           created_at=stamp, source_ref="yoraito:suggest")
        rules[rule.key] = rule
        result.added.append(rule)
    if result.added:
        _save(store, group_id, rules.values(), "suggest")
    return result


# -- people's decisions -----------------------------------------------------------------------------------


def set_rule(store: SnapshotStore, group_id: str, member_tenant_id: str, account_id: str, standard_code: str, *,
             confirmed_by: str, override_cross_class: bool = False, reason: str | None = None,
             now: datetime | None = None) -> MappingRule:
    """Map one member account to ``standard_code`` as a confirmed rule,
    replacing any rule the account had."""
    group = load_group(store, group_id)
    if member_tenant_id not in group.member_ids:
        raise MappingError(f"{member_tenant_id} is not a member of {group_id}")
    chart = load_chart(store, group_id)
    standard = chart.get(standard_code)
    if standard is None:
        raise MappingError(f"{standard_code} is not in the standard chart {chart.name}")
    accounts = {a.account_id: a for a in source_accounts(store, member_tenant_id)}
    rules = {r.key: r for r in load_mapping(store, group_id)}
    account = accounts.get(account_id)
    if account is None:
        existing = rules.get((member_tenant_id, account_id))
        if existing is None:
            raise MappingError(f"{member_tenant_id} has no account {account_id}")
        account = SourceAccount(member_tenant_id, existing.source_system, account_id, existing.account_code,
                                existing.account_name or account_id, existing.account_type,
                                existing.account_classification)
    if _crosses(account.classification, chart, standard_code) and not override_cross_class:
        raise MappingError(f"{account.account_name} is {account.classification} but {standard.code} "
                           f"{standard.name} is {standard.classification}; pass override_cross_class=True "
                           f"to map across classifications")
    stamp = now_utc(now)
    previous = rules.get((member_tenant_id, account_id))
    rule = MappingRule(member_tenant_id, account.source_system, account_id, account.account_code,
                       account.account_name, account.account_type, account.classification, standard_code,
                       CONFIRMED, None, reason or "set by hand", override_cross_class,
                       previous.created_at if previous else stamp, confirmed_by, stamp, f"user:{confirmed_by}")
    rules[rule.key] = rule
    _save(store, group_id, rules.values(), "set_rule")
    return rule


def confirm_rules(store: SnapshotStore, group_id: str, *, confirmed_by: str,
                  keys: Iterable[tuple[str, str]] | None = None, min_confidence: float | None = None,
                  now: datetime | None = None) -> list[MappingRule]:
    """Confirm suggested rules as they are: the ``(member tenant, account id)``
    pairs in ``keys``, or with ``keys`` left out every suggestion whose
    confidence is at least ``min_confidence`` (required then)."""
    if keys is None and min_confidence is None:
        raise MappingError("name the rules to confirm, or give min_confidence to confirm suggestions in bulk")
    rules = {r.key: r for r in load_mapping(store, group_id)}
    wanted = set(keys) if keys is not None else None
    if wanted is not None:
        unknown = sorted(k for k in wanted if k not in rules)
        if unknown:
            raise MappingError(f"no rule for {', '.join('/'.join(k) for k in unknown)}")
    stamp = now_utc(now)
    confirmed = []
    for key, rule in rules.items():
        if rule.confirmed:
            continue
        if wanted is not None and key not in wanted:
            continue
        if wanted is None and (rule.confidence or 0) < min_confidence:
            continue
        rules[key] = replace(rule, status=CONFIRMED, confirmed_by=confirmed_by, confirmed_at=stamp,
                             source_ref=f"user:{confirmed_by}")
        confirmed.append(rules[key])
    if confirmed:
        _save(store, group_id, rules.values(), "confirm")
    return confirmed


def delete_rule(store: SnapshotStore, group_id: str, member_tenant_id: str, account_id: str) -> bool:
    """Remove an account's rule (the next :func:`suggest_mappings` suggests it again)."""
    rules = {r.key: r for r in load_mapping(store, group_id)}
    if rules.pop((member_tenant_id, account_id), None) is None:
        return False
    _save(store, group_id, rules.values(), "delete_rule")
    return True


def usable_rules(rules: Iterable[MappingRule], include_suggested: bool = False) -> dict[tuple[str, str], MappingRule]:
    return {r.key: r for r in rules if r.confirmed or include_suggested}


# -- validation ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class AccountBalance:
    account: SourceAccount
    balance: Decimal  # debit-positive, member currency
    currency: str | None
    suggested_code: str | None = None  # an unconfirmed suggestion exists


@dataclass(frozen=True)
class RuleProblem:
    problem: str  # "cross_classification" or "unknown_code"
    detail: str
    rule: MappingRule | None = None
    entry_id: str | None = None  # an elimination entry, for unknown codes there


@dataclass
class MappingReport:
    as_of: date | None
    unmapped: list[AccountBalance] = field(default_factory=list)
    awaiting_confirmation: list[AccountBalance] = field(default_factory=list)
    problems: list[RuleProblem] = field(default_factory=list)
    missing_data: list[str] = field(default_factory=list)
    rules: int = 0
    confirmed: int = 0

    def ready(self, include_suggested: bool = False) -> bool:
        """Whether consolidation can run on this mapping."""
        return not (self.unmapped or self.problems or self.missing_data
                    or (self.awaiting_confirmation and not include_suggested))

    @property
    def ok(self) -> bool:
        return self.ready()

    def summary(self) -> str:
        parts = []
        if self.unmapped:
            parts.append(f"{len(self.unmapped)} account(s) with a balance have no rule: "
                         + ", ".join(f"{a.account.tenant_id}/{a.account.account_name}" for a in self.unmapped[:5])
                         + (" ..." if len(self.unmapped) > 5 else ""))
        if self.awaiting_confirmation:
            parts.append(f"{len(self.awaiting_confirmation)} account(s) with a balance have only an unconfirmed "
                         "suggestion")
        parts += [p.detail for p in self.problems[:5]]
        if len(self.problems) > 5:
            parts.append(f"{len(self.problems) - 5} more rule problem(s)")
        parts += self.missing_data
        return "; ".join(parts) or "complete"


def check_rules(rules: Iterable[MappingRule], chart: StandardChart, members: Iterable[str]) -> list[RuleProblem]:
    """Rules of current members that point at unknown codes or cross classifications without the override."""
    members = set(members)
    problems = []
    for rule in sorted(rules, key=lambda r: r.key):
        if rule.member_tenant_id not in members:
            continue
        standard = chart.get(rule.standard_code)
        if standard is None:
            problems.append(RuleProblem("unknown_code", f"{rule.member_tenant_id}/{rule.account_name} maps to "
                                                        f"{rule.standard_code}, which is not in the chart", rule))
        elif _crosses(rule.account_classification, chart, rule.standard_code) and not rule.cross_class_override:
            problems.append(RuleProblem("cross_classification",
                                        f"{rule.member_tenant_id}/{rule.account_name} is "
                                        f"{rule.account_classification} but maps to {standard.code} "
                                        f"{standard.name} ({standard.classification}) without an override", rule))
    return problems


def check_balances(report: MappingReport, balances: Iterable[AccountBalance], rules: Iterable[MappingRule],
                   include_suggested: bool, moved: frozenset = frozenset()) -> None:
    """Sort accounts with a balance (or in ``moved``: they moved and netted to
    zero) into ``unmapped`` and ``awaiting_confirmation``."""
    by_key = {r.key: r for r in rules}
    for item in balances:
        if item.balance == 0 and item.account.key not in moved:
            continue
        rule = by_key.get(item.account.key)
        if rule is None:
            report.unmapped.append(item)
        elif not rule.confirmed and not include_suggested:
            report.awaiting_confirmation.append(replace(item, suggested_code=rule.standard_code))


def trial_balance_balances(rows: Iterable[dict], tenant_id: str) -> list[AccountBalance]:
    out = []
    for row in rows:
        account = SourceAccount(tenant_id, row["source_system"], row["account_id"], row["account_code"],
                                row["account_name"], row["account_type"],
                                normalize_classification(row["classification"]))
        out.append(AccountBalance(account, net(row), row["currency"]))
    return out


def validate_mapping(store: SnapshotStore, group_id: str, as_of: date | None = None, basis: str = "Accrual",
                     include_suggested: bool = False) -> MappingReport:
    """What stands between the mapping and a consolidation as of ``as_of``.

    Balances come from each member's trial balance as of ``as_of``, or its
    latest trial balance when ``as_of`` is left out. A member without one is
    listed in ``missing_data``.
    """
    group = load_group(store, group_id)
    chart = load_chart(store, group_id)
    rules = load_mapping(store, group_id)
    report = MappingReport(as_of, rules=len(rules), confirmed=sum(r.confirmed for r in rules))
    report.problems = check_rules(rules, chart, group.member_ids)
    for entry in load_eliminations(store, group_id):
        for line in entry.lines:
            if line.standard_code not in chart:
                report.problems.append(RuleProblem("unknown_code", f"elimination {entry.entry_id} uses "
                                                   f"{line.standard_code}, which is not in the chart",
                                                   entry_id=entry.entry_id))
    for member in group.members:
        if as_of is None:
            rows = latest_trial_balance(store, member.tenant_id)
            if not rows and not store.latest(member.tenant_id, "trial_balance"):
                report.missing_data.append(f"{member.tenant_id} has no trial balance; pull one first")
        else:
            try:
                rows = member_trial_balance(store, member.tenant_id, as_of, basis)[1]
            except MissingDataError as error:
                report.missing_data.append(str(error))
                continue
        check_balances(report, trial_balance_balances(rows, member.tenant_id), rules, include_suggested)
    return report
