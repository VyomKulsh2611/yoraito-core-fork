"""The consolidated trial balance and P&L by month.

Trial balance as of a date (:func:`consolidated_trial_balance`):

1. Each member's trial balance as of that date (the newest snapshot for that
   date and basis; a trial balance for another date is never used instead).
   Each must balance in its own currency.
2. Every account with a balance must have a usable rule (confirmed, or
   suggested with ``include_suggested``) to a code in the chart, and no rule
   may cross classifications without its override; otherwise
   :class:`~.errors.MappingIncompleteError` with the full report.
3. Members in another currency are translated: balance-sheet lines at the
   closing rate of the date, P&L lines (which are the fiscal year to date, as
   every connector's trial balance gives them) at the average rate for the
   fiscal year to date. Which rate applies follows the standard account the
   line lands on. Translated amounts are rounded to the cent. Any missing
   rate stops the run with :class:`~.errors.MissingRateError` naming all of
   them.
4. A member's translated lines no longer net to zero; the difference (the
   currency translation adjustment, plus at most a few cents of rounding)
   goes to the chart's ``cta`` account in equity, per member, so every member
   and the whole consolidation balance.
5. Elimination entries are added (see :mod:`.eliminations` for which lines
   count as of a date) and shown apart from the members.

Every line keeps what it is made of (:class:`Contribution`): each member
account with its local amount, rate and translated amount, each elimination
line and each member's CTA, for drill-down. Equity is translated at the
closing rate like the rest of the balance sheet (no historical rates), so the
CTA holds this year's P&L at average versus closing rates.

P&L by month (:func:`consolidated_profit_and_loss`): each member's movement in
each month (:func:`~.sources.month_activity`: the general ledger month, else
the month's column of the member's own P&L report), mapped, translated at that
month's average rate, plus elimination P&L lines dated in the month. Only
whole calendar months.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from ..storage import SnapshotInfo, SnapshotStore
from .chart import CTA, PROFIT_AND_LOSS, RETAINED_EARNINGS, StandardAccount, StandardChart
from .eliminations import EliminationEntry, load_eliminations
from .errors import ConsolidationError, MappingIncompleteError, MissingDataError, MissingRateError
from .fx import AVERAGE, CLOSING, NeededRate, RateBook, load_fx_rates
from .group import ConsolidationGroup, Member, load_chart, load_group
from .mapping import (
    AccountBalance,
    MappingReport,
    MappingRule,
    RuleProblem,
    check_balances,
    check_rules,
    load_mapping,
    trial_balance_balances,
    usable_rules,
)
from .sources import SourceAccount, member_trial_balance, month_activity, month_end, net, source_accounts

ZERO = Decimal(0)
CENT = Decimal("0.01")
ONE = Decimal(1)
SAME_CURRENCY = "same_currency"
REPORTING = "reporting"


def translate(amount: Decimal, rate: Decimal) -> Decimal:
    return (amount * rate).quantize(CENT, rounding=ROUND_HALF_UP)


def fiscal_year_start(as_of: date, start_month: int) -> date:
    year = as_of.year if as_of.month >= start_month else as_of.year - 1
    return date(year, start_month, 1)


@dataclass(frozen=True)
class Contribution:
    """One amount behind a consolidated line."""
    kind: str  # "member", "elimination" or "cta"
    member_tenant_id: str | None
    source_system: str | None
    account_id: str | None  # the member's account, or the elimination entry id
    account_code: str | None
    account_name: str
    local_amount: Decimal  # debit-positive, in local_currency
    local_currency: str
    rate_type: str  # closing, average, same_currency, reporting (eliminations), cta
    rate: Decimal
    amount: Decimal  # debit-positive, in the reporting currency
    source_ref: str


@dataclass
class ConsolidatedLine:
    account: StandardAccount
    by_member: dict[str, Decimal] = field(default_factory=dict)  # translated, debit-positive
    eliminations: Decimal = ZERO
    contributions: list[Contribution] = field(default_factory=list)

    @property
    def code(self) -> str:
        return self.account.code

    @property
    def amount(self) -> Decimal:
        """Consolidated, debit-positive: members plus eliminations."""
        return sum(self.by_member.values(), ZERO) + self.eliminations

    @property
    def debit(self) -> Decimal:
        return max(self.amount, ZERO)

    @property
    def credit(self) -> Decimal:
        return max(-self.amount, ZERO)

    def add(self, contribution: Contribution) -> None:
        self.contributions.append(contribution)
        if contribution.kind == "elimination":
            self.eliminations += contribution.amount
        else:
            key = contribution.member_tenant_id or ""
            self.by_member[key] = self.by_member.get(key, ZERO) + contribution.amount


@dataclass(frozen=True)
class MemberTranslation:
    member: Member
    currency: str
    snapshot_id: str | None
    closing_rate: Decimal  # 1 when the member reports in the group's currency
    average_rate: Decimal
    cta: Decimal


@dataclass
class ConsolidatedTrialBalance:
    group_id: str
    as_of: date
    period_start: date  # first day of the fiscal year the P&L lines cover
    currency: str
    basis: str
    members: list[MemberTranslation]
    lines: list[ConsolidatedLine]

    def line(self, code: str) -> ConsolidatedLine:
        for line in self.lines:
            if line.code == code:
                return line
        raise KeyError(code)

    def totals(self) -> tuple[Decimal, Decimal]:
        return (sum((line.debit for line in self.lines), ZERO), sum((line.credit for line in self.lines), ZERO))

    @property
    def snapshots(self) -> dict[str, str | None]:
        """The member trial balance snapshot each member's figures came from (evidence)."""
        return {m.member.tenant_id: m.snapshot_id for m in self.members}

    def trial_balance_rows(self) -> list[dict]:
        """Rows for the group tenant's ``trial_balance``: one per standard account."""
        return [{
            "tenant_id": self.group_id, "source_system": "consolidation", "as_of": self.as_of,
            "account_id": line.code, "account_code": line.code, "account_name": line.account.name,
            "account_type": line.account.section, "classification": line.account.classification,
            "debit": line.debit, "credit": line.credit, "currency": self.currency,
            "source_ref": f"consolidation:{self.group_id}/trial_balance?as_of={self.as_of.isoformat()}#{line.code}",
        } for line in self.lines]

    def detail_rows(self) -> list[dict]:
        """Rows for ``consolidation_detail``: every contribution behind every line."""
        return [{
            "tenant_id": self.group_id, "as_of": self.as_of, "standard_code": line.code,
            "standard_name": line.account.name, "contributor": c.kind, "member_tenant_id": c.member_tenant_id,
            "source_system": c.source_system, "account_id": c.account_id, "account_code": c.account_code,
            "account_name": c.account_name, "local_amount": c.local_amount, "local_currency": c.local_currency,
            "rate_type": c.rate_type, "rate": c.rate, "amount": c.amount, "currency": self.currency,
            "source_ref": c.source_ref,
        } for line in self.lines for c in line.contributions]


# -- shared steps --------------------------------------------------------------------------------------


@dataclass
class _Setup:
    group: ConsolidationGroup
    chart: StandardChart
    rules: list[MappingRule]
    usable: dict[tuple[str, str], MappingRule]
    rates: RateBook
    eliminations: list[EliminationEntry]


def _setup(store: SnapshotStore, group_id: str, include_suggested: bool) -> _Setup:
    group = load_group(store, group_id)
    chart = load_chart(store, group_id)
    rules = load_mapping(store, group_id)
    eliminations = load_eliminations(store, group_id)
    for entry in eliminations:
        if entry.currency != group.reporting_currency:
            raise ConsolidationError(f"elimination {entry.entry_id} is in {entry.currency}, the group reports in "
                                     f"{group.reporting_currency}; enter it again")
    return _Setup(group, chart, rules, usable_rules(rules, include_suggested), RateBook(load_fx_rates(store, group_id)),
                  eliminations)


def _require_mapping(setup: _Setup, as_of: date | None, balances: list[AccountBalance],
                     include_suggested: bool, moved: frozenset = frozenset()) -> None:
    report = MappingReport(as_of, rules=len(setup.rules), confirmed=sum(r.confirmed for r in setup.rules))
    used = {b.account.key for b in balances if b.balance != 0 or b.account.key in moved}
    report.problems = check_rules((r for r in setup.usable.values() if r.key in used), setup.chart,
                                  setup.group.member_ids)
    for entry in setup.eliminations:
        for line in entry.lines:
            if line.standard_code not in setup.chart:
                report.problems.append(_unknown_elimination_code(entry, line.standard_code))
    check_balances(report, balances, setup.rules, include_suggested, moved)
    if not report.ready(include_suggested):
        raise MappingIncompleteError(report)


def _unknown_elimination_code(entry: EliminationEntry, code: str) -> RuleProblem:
    return RuleProblem("unknown_code", f"elimination {entry.entry_id} uses {code}, which is not in the chart",
                       entry_id=entry.entry_id)


def _currency(rows: list[dict], tenant_id: str, fallback: str) -> str:
    found = {r["currency"] for r in rows if r["currency"]}
    if len(found) > 1:
        raise ConsolidationError(f"{tenant_id}'s trial balance mixes currencies {sorted(found)}")
    return found.pop() if found else fallback


# -- trial balance -----------------------------------------------------------------------------------------


def consolidated_trial_balance(store: SnapshotStore, group_id: str, as_of: date, basis: str = "Accrual",
                               include_suggested: bool = False) -> ConsolidatedTrialBalance:
    """The group's trial balance as of ``as_of`` in its reporting currency (see the module notes)."""
    setup = _setup(store, group_id, include_suggested)
    group, chart = setup.group, setup.chart
    reporting = group.reporting_currency
    period_start = fiscal_year_start(as_of, group.fiscal_year_start_month)

    loaded: dict[str, tuple[SnapshotInfo, list[dict]]] = {}
    missing_data = []
    for member in group.members:
        try:
            loaded[member.tenant_id] = member_trial_balance(store, member.tenant_id, as_of, basis)
        except MissingDataError as error:
            missing_data.append(str(error))
    if missing_data:
        raise MissingDataError("; ".join(missing_data))

    balances = [b for m in group.members for b in trial_balance_balances(loaded[m.tenant_id][1], m.tenant_id)]
    _require_mapping(setup, as_of, balances, include_suggested)

    currencies = {m.tenant_id: _currency(loaded[m.tenant_id][1], m.tenant_id, reporting) for m in group.members}
    needed: list[NeededRate] = []
    for currency in currencies.values():
        if currency != reporting:
            needed += [RateBook.closing(currency, reporting, as_of),
                       RateBook.average(currency, reporting, period_start, as_of)]
    missing = [n for n in dict.fromkeys(needed) if setup.rates.get(n) is None]
    if missing:
        raise MissingRateError(missing)
    cta = chart.with_role(CTA)
    if cta is None and any(c != reporting for c in currencies.values()):
        raise ConsolidationError(f"chart {chart.name} has no account with role 'cta' for the currency "
                                 "translation adjustment")

    lines: dict[str, ConsolidatedLine] = {}

    def line_for(account: StandardAccount) -> ConsolidatedLine:
        return lines.setdefault(account.code, ConsolidatedLine(account))

    translations = []
    for member in group.members:
        info, rows = loaded[member.tenant_id]
        currency = currencies[member.tenant_id]
        foreign = currency != reporting
        closing = setup.rates.get(RateBook.closing(currency, reporting, as_of)) if foreign else ONE
        average = setup.rates.get(RateBook.average(currency, reporting, period_start, as_of)) if foreign else ONE
        debits = sum((r["debit"] for r in rows), ZERO)
        credits = sum((r["credit"] for r in rows), ZERO)
        if debits != credits:
            raise ConsolidationError(f"{member.tenant_id}'s trial balance as of {as_of} does not balance "
                                     f"(debits {debits}, credits {credits})")
        translated_total = ZERO
        for row in rows:
            local = net(row)
            if local == 0:
                continue
            account = chart.get(setup.usable[(member.tenant_id, row["account_id"])].standard_code)
            if not foreign:
                rate_type, rate = SAME_CURRENCY, ONE
            elif account.is_balance_sheet:
                rate_type, rate = CLOSING, closing
            else:
                rate_type, rate = AVERAGE, average
            amount = translate(local, rate)
            translated_total += amount
            line_for(account).add(Contribution(
                "member", member.tenant_id, row["source_system"], row["account_id"], row["account_code"],
                row["account_name"], local, currency, rate_type, rate, amount, row["source_ref"]))
        member_cta = -translated_total
        if member_cta:
            line_for(cta).add(Contribution(
                "cta", member.tenant_id, None, None, None, f"Currency translation adjustment ({member.label})",
                ZERO, currency, "cta", ONE, member_cta,
                f"consolidation:{group.group_id}/cta?as_of={as_of.isoformat()}#{member.tenant_id}"))
        translations.append(MemberTranslation(member, currency, info.snapshot_id, closing, average, member_cta))

    retained = chart.with_role(RETAINED_EARNINGS)
    for entry in setup.eliminations:
        if entry.entry_date > as_of:
            continue
        for line in entry.lines:
            account = chart.get(line.standard_code)
            if account.statement == PROFIT_AND_LOSS and entry.entry_date < period_start:
                if retained is None:
                    raise ConsolidationError(f"elimination {entry.entry_id} has P&L lines from an earlier fiscal "
                                             f"year and chart {chart.name} has no 'retained_earnings' account")
                account = retained
            line_for(account).add(Contribution(
                "elimination", None, None, entry.entry_id, None, entry.description, line.amount, reporting,
                REPORTING, ONE, line.amount,
                f"consolidation:{group.group_id}/eliminations#{entry.entry_id}"))

    ordered = [lines[a.code] for a in chart.ordered() if a.code in lines]
    return ConsolidatedTrialBalance(group.group_id, as_of, period_start, reporting, basis, translations, ordered)


# -- P&L by month --------------------------------------------------------------------------------------------


@dataclass
class ConsolidatedProfitAndLoss:
    group_id: str
    start: date
    end: date
    currency: str
    basis: str
    members: list[Member]
    months: list[date]
    accounts: dict[str, StandardAccount]
    by_month: dict[str, list[Decimal]]  # code -> consolidated movement per month (eliminations included)
    by_member: dict[str, dict[str, Decimal]]  # code -> member -> movement for the whole period
    eliminations: dict[str, Decimal]  # code -> elimination movement for the whole period
    sources: dict[tuple[str, str], str]  # (member, YYYY-MM) -> "general_ledger:<snapshot>" or "report_cells:..."
    # code -> (month, contribution): each member account's movement per month, and each elimination line
    detail: dict[str, list[tuple[date, Contribution]]] = field(default_factory=dict)

    def total(self, code: str) -> Decimal:
        return sum(self.by_month.get(code, []), ZERO)


def month_starts(start: date, end: date) -> list[date]:
    out, current = [], start.replace(day=1)
    while current <= end:
        out.append(current)
        current = date(current.year + current.month // 12, current.month % 12 + 1, 1)
    return out


def consolidated_profit_and_loss(store: SnapshotStore, group_id: str, start: date, end: date,
                                 basis: str = "Accrual", include_suggested: bool = False) -> ConsolidatedProfitAndLoss:
    """Monthly P&L for whole months ``start``..``end`` (see the module notes)."""
    if start.day != 1 or end != month_end(end) or start > end:
        raise ConsolidationError("the P&L covers whole months: start on a 1st, end on a month end")
    setup = _setup(store, group_id, include_suggested)
    group, chart = setup.group, setup.chart
    reporting = group.reporting_currency
    months = month_starts(start, end)

    activity = {}
    missing_data = []
    for member in group.members:
        known = {a.account_id: a for a in source_accounts(store, member.tenant_id)}
        for month in months:
            try:
                activity[(member.tenant_id, month)] = month_activity(store, member.tenant_id, month, basis, known)
            except MissingDataError as error:
                missing_data.append(str(error))
    if missing_data:
        raise MissingDataError("; ".join(missing_data))

    def lands_on_pnl(tenant_id: str, account: SourceAccount) -> bool:
        rule = setup.usable.get((tenant_id, account.account_id))
        if rule is not None and rule.standard_code in chart:
            return chart.get(rule.standard_code).statement == PROFIT_AND_LOSS
        return account.classification in ("Revenue", "Expense")

    # Accounts that move the P&L in any month need a usable rule; the period's movement stands in for a balance.
    period: dict[tuple[str, str], AccountBalance] = {}
    moved = set()
    for (tenant_id, _), found in activity.items():
        for account_id, amount in found.amounts.items():
            account = found.accounts[account_id]
            if not lands_on_pnl(tenant_id, account):
                continue
            prior = period.get((tenant_id, account_id))
            period[(tenant_id, account_id)] = AccountBalance(account, (prior.balance if prior else ZERO) + amount,
                                                             found.currency)
            if amount:
                moved.add((tenant_id, account_id))
    _require_mapping(setup, end, list(period.values()), include_suggested, frozenset(moved))

    needed = []
    for (_, month), found in activity.items():
        if found.currency and found.currency != reporting and any(found.amounts.values()):
            needed.append(RateBook.average(found.currency, reporting, month, month_end(month)))
    missing = [n for n in dict.fromkeys(needed) if setup.rates.get(n) is None]
    if missing:
        raise MissingRateError(missing)

    index = {m: i for i, m in enumerate(months)}
    by_month: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO] * len(months))
    by_member: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: ZERO))
    eliminations: dict[str, Decimal] = defaultdict(lambda: ZERO)
    detail: dict[str, list[tuple[date, Contribution]]] = defaultdict(list)
    sources = {}
    for (tenant_id, month), found in sorted(activity.items()):
        sources[(tenant_id, f"{month:%Y-%m}")] = f"{found.source}:{','.join(found.snapshot_ids)}"
        foreign = bool(found.currency) and found.currency != reporting
        rate = setup.rates.get(RateBook.average(found.currency, reporting, month, month_end(month))) if foreign \
            else ONE
        for account_id, local in sorted(found.amounts.items()):
            account = found.accounts[account_id]
            if local == 0 or not lands_on_pnl(tenant_id, account):
                continue
            code = setup.usable[(tenant_id, account_id)].standard_code
            amount = translate(local, rate)
            by_month[code][index[month]] += amount
            by_member[code][tenant_id] += amount
            detail[code].append((month, Contribution(
                "member", tenant_id, account.source_system, account_id, account.account_code, account.account_name,
                local, found.currency or reporting, AVERAGE if foreign else SAME_CURRENCY, rate, amount,
                found.refs.get(account_id, ""))))
    for entry in setup.eliminations:
        if not start <= entry.entry_date <= end:
            continue
        for line in entry.lines:
            account = chart.get(line.standard_code)
            if account.statement != PROFIT_AND_LOSS:
                continue
            month = entry.entry_date.replace(day=1)
            by_month[account.code][index[month]] += line.amount
            eliminations[account.code] += line.amount
            detail[account.code].append((month, Contribution(
                "elimination", None, None, entry.entry_id, None, entry.description, line.amount, reporting,
                REPORTING, ONE, line.amount, f"consolidation:{group.group_id}/eliminations#{entry.entry_id}")))
    return ConsolidatedProfitAndLoss(
        group.group_id, start, end, reporting, basis, list(group.members), months,
        {a.code: a for a in chart.accounts if a.statement == PROFIT_AND_LOSS}, dict(by_month),
        {code: dict(members) for code, members in by_member.items()}, dict(eliminations), sources, dict(detail))
