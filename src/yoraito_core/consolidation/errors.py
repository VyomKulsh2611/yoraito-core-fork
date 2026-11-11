"""Errors the consolidation API raises. All are ``ValueError`` subclasses, so a
caller that only wants to show the message can catch ``ConsolidationError``."""

from __future__ import annotations


class ConsolidationError(ValueError):
    """Something about the group, its data or its setup stops the work."""


class ChartError(ConsolidationError):
    """A standard chart failed validation. ``problems`` lists every reason."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = list(problems)
        super().__init__("invalid standard chart: " + "; ".join(self.problems))


class MappingError(ConsolidationError):
    """A mapping rule cannot be set as asked (unknown account or code, or a
    mapping across classifications without an explicit override)."""


class MappingIncompleteError(ConsolidationError):
    """Accounts with a balance are unmapped, or rules are invalid; ``report``
    is the :class:`~yoraito_core.consolidation.mapping.MappingReport`."""

    def __init__(self, report) -> None:
        self.report = report
        super().__init__("mapping is not complete: " + report.summary())


class MissingRateError(ConsolidationError):
    """Exchange rates the translation needs are not entered. ``missing`` lists
    each one as a :class:`~yoraito_core.consolidation.fx.NeededRate`."""

    def __init__(self, missing) -> None:
        self.missing = list(missing)
        super().__init__("missing exchange rates: " + "; ".join(m.describe() for m in self.missing))


class MissingDataError(ConsolidationError):
    """A member has no trial balance, ledger or P&L for the date or month asked."""
