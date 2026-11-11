"""Chart-of-accounts mapping and multi-company consolidation.

The controller's path (yoraito-sync PRD, Journey 2):

1. Connect and sync the companies (each is a tenant: ``qbo-...``,
   ``xero-...``, ``zoho-...``).
2. :func:`create_group`: a group with its members, reporting currency, fiscal
   year start and standard chart (:data:`DEFAULT_CHART` or a validated
   custom one, :func:`set_chart`). It lives in the tenant ``group-<slug>``.
3. :func:`suggest_mappings`: a deterministic suggestion for every member
   account, by account type per source system, then name and code
   (:mod:`.suggest`). People confirm (:func:`confirm_rules`) or set
   (:func:`set_rule`) rules; confirmed rules are never overwritten by a new
   suggestion run.
4. :func:`validate_mapping`: unmapped accounts with a balance, suggestions
   awaiting confirmation, mappings across classifications, unknown codes.
5. :func:`set_fx_rates` for members in other currencies (closing and average
   rates), :func:`add_elimination` for intercompany eliminations.
6. :func:`consolidated_trial_balance` as of a date, with drill-down to every
   member account; :func:`consolidated_profit_and_loss` by month;
   :func:`write_consolidation` stores both and the P&L and balance sheet as
   ``report_cells`` in the group tenant for report tables and Excel export.

Everything is stored as snapshots, so each version of the setup and of every
consolidation stays readable as evidence. What is not done: automatic
intercompany matching, historical rates for equity, minority interests, and
members with different fiscal years.
"""

from .chart import (
    CTA,
    DEFAULT_CHART,
    RETAINED_EARNINGS,
    SECTION,
    SECTION_DEFAULT,
    SECTIONS,
    Section,
    StandardAccount,
    StandardChart,
    validate_chart,
)
from .consolidate import (
    ConsolidatedLine,
    ConsolidatedProfitAndLoss,
    ConsolidatedTrialBalance,
    Contribution,
    MemberTranslation,
    consolidated_profit_and_loss,
    consolidated_trial_balance,
)
from .eliminations import EliminationEntry, EliminationLine, add_elimination, delete_elimination, load_eliminations
from .errors import (
    ChartError,
    ConsolidationError,
    MappingError,
    MappingIncompleteError,
    MissingDataError,
    MissingRateError,
)
from .fx import AVERAGE, CLOSING, FxRate, NeededRate, delete_fx_rate, load_fx_rates, set_fx_rates
from .group import (
    ConsolidationGroup,
    Member,
    create_group,
    group_tenant_id,
    list_groups,
    load_chart,
    load_group,
    set_chart,
    update_group,
)
from .mapping import (
    CONFIRMED,
    SUGGESTED,
    AccountBalance,
    MappingReport,
    MappingRule,
    RuleProblem,
    SuggestResult,
    confirm_rules,
    delete_rule,
    load_mapping,
    set_rule,
    suggest_mappings,
    validate_mapping,
)
from .reports import balance_sheet_cells, profit_and_loss_cells, write_consolidation
from .sources import SourceAccount, source_accounts
from .suggest import Suggestion, suggest_rule

__all__ = [
    "AVERAGE", "CLOSING", "CONFIRMED", "CTA", "DEFAULT_CHART", "RETAINED_EARNINGS", "SECTION", "SECTIONS",
    "SECTION_DEFAULT", "SUGGESTED",
    "AccountBalance", "ChartError", "ConsolidatedLine", "ConsolidatedProfitAndLoss", "ConsolidatedTrialBalance",
    "ConsolidationError", "ConsolidationGroup", "Contribution", "EliminationEntry", "EliminationLine", "FxRate",
    "MappingError", "MappingIncompleteError", "MappingReport", "MappingRule", "Member", "MemberTranslation",
    "MissingDataError", "MissingRateError", "NeededRate", "RuleProblem", "Section", "SourceAccount",
    "StandardAccount", "StandardChart", "SuggestResult", "Suggestion",
    "add_elimination", "balance_sheet_cells", "confirm_rules", "consolidated_profit_and_loss",
    "consolidated_trial_balance", "create_group", "delete_elimination", "delete_fx_rate", "delete_rule",
    "group_tenant_id", "list_groups", "load_chart", "load_eliminations", "load_fx_rates", "load_group",
    "load_mapping", "profit_and_loss_cells", "set_chart", "set_fx_rates", "set_rule", "source_accounts",
    "suggest_mappings", "suggest_rule", "update_group", "validate_chart", "validate_mapping",
    "write_consolidation",
]
