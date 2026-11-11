"""Consolidation groups and the chart each one uses, kept in snapshot storage.

A group lives in its own tenant, ``group-<slug>``, beside the member
companies' tenants (``qbo-...``, ``xero-...``, ``zoho-...``). Its setup is a
set of datasets there (``consolidation_group``, ``standard_chart``,
``coa_mapping``, ``fx_rates``, ``eliminations``), each change written as a new
snapshot, so every earlier version of the setup can be read back and cited as
evidence like any synced data.

Each change reads the latest snapshot, edits it and writes the whole dataset
back. That is right for one local daemon; two processes editing the same
group at the same moment could lose one edit.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from ..ledger import to_table
from ..storage import SnapshotInfo, SnapshotStore
from .chart import DEFAULT_CHART, StandardAccount, StandardChart, validate_chart
from .errors import ConsolidationError

GROUP_PREFIX = "group-"
_SLUG = re.compile(r"[^a-z0-9]+")
_CURRENCY = re.compile(r"^[A-Z]{3}$")
_TENANT = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")


@dataclass(frozen=True)
class Member:
    tenant_id: str
    name: str | None = None

    @property
    def label(self) -> str:
        return self.name or self.tenant_id


@dataclass(frozen=True)
class ConsolidationGroup:
    group_id: str  # also the group's tenant id
    name: str
    reporting_currency: str
    fiscal_year_start_month: int
    chart_name: str
    members: tuple[Member, ...]
    created_by: str | None = None
    created_at: datetime | None = None
    updated_by: str | None = None
    updated_at: datetime | None = None

    @property
    def member_ids(self) -> list[str]:
        return [m.tenant_id for m in self.members]

    def member(self, tenant_id: str) -> Member:
        for m in self.members:
            if m.tenant_id == tenant_id:
                return m
        raise KeyError(tenant_id)


def slugify(name: str) -> str:
    slug = _SLUG.sub("-", name.lower()).strip("-")[:100].strip("-")
    if not slug:
        raise ConsolidationError(f"cannot make a group id from {name!r}")
    return slug


def group_tenant_id(slug: str) -> str:
    return f"{GROUP_PREFIX}{slugify(slug)}"


def check_currency(code: str) -> str:
    if not isinstance(code, str) or not _CURRENCY.match(code):
        raise ConsolidationError(f"currency must be a three-letter ISO code in capitals, not {code!r}")
    return code


def now_utc(now: datetime | None) -> datetime:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc)


# -- reading and writing a group's datasets ------------------------------------------------------


def read_rows(store: SnapshotStore, group_id: str, dataset: str) -> list[dict]:
    """The latest snapshot of a group dataset as rows; empty when there is none."""
    try:
        _, table = store.read(group_id, dataset)
    except KeyError:
        return []
    return table.to_pylist()


def write_rows(store: SnapshotStore, group_id: str, dataset: str, rows: list[dict],
               params: dict | None = None) -> tuple[SnapshotInfo, bool]:
    return store.write(group_id, dataset, to_table(dataset, rows), params or {})


# -- groups ----------------------------------------------------------------------------------------


def _members(store: SnapshotStore, members) -> tuple[Member, ...]:
    out: list[Member] = []
    for item in members:
        if isinstance(item, Member):
            member = item
        elif isinstance(item, dict):
            member = Member(item.get("tenant_id"), item.get("name"))
        elif isinstance(item, (tuple, list)):
            member = Member(*item)
        else:
            member = Member(item)
        if not isinstance(member.tenant_id, str) or not _TENANT.match(member.tenant_id):
            raise ConsolidationError(f"invalid member tenant id {member.tenant_id!r}")
        if member.tenant_id.startswith(GROUP_PREFIX):
            raise ConsolidationError(f"{member.tenant_id} is a group; groups cannot be members of groups")
        if any(m.tenant_id == member.tenant_id for m in out):
            raise ConsolidationError(f"{member.tenant_id} is listed twice")
        if not store.snapshots(member.tenant_id):
            raise ConsolidationError(f"no data stored for {member.tenant_id}; connect and sync it first")
        out.append(member)
    if not out:
        raise ConsolidationError("a group needs at least one member")
    return tuple(out)


def _group_rows(group: ConsolidationGroup) -> list[dict]:
    return [{
        "tenant_id": group.group_id, "name": group.name, "reporting_currency": group.reporting_currency,
        "fiscal_year_start_month": group.fiscal_year_start_month, "chart_name": group.chart_name,
        "member_index": i, "member_tenant_id": m.tenant_id, "member_name": m.name,
        "created_by": group.created_by, "created_at": group.created_at,
        "updated_by": group.updated_by, "updated_at": group.updated_at,
        "source_ref": f"user:{group.updated_by or group.created_by or 'unknown'}",
    } for i, m in enumerate(group.members)]


def _check_group(group: ConsolidationGroup) -> None:
    if not group.name.strip():
        raise ConsolidationError("a group needs a name")
    check_currency(group.reporting_currency)
    if not 1 <= group.fiscal_year_start_month <= 12:
        raise ConsolidationError("fiscal_year_start_month must be 1-12")


def create_group(store: SnapshotStore, name: str, members, reporting_currency: str, *, created_by: str,
                 slug: str | None = None, fiscal_year_start_month: int = 1, chart: StandardChart | None = None,
                 now: datetime | None = None) -> ConsolidationGroup:
    """Create a group under ``group-<slug>`` (the slug defaults to one made
    from ``name``) with ``chart`` or :data:`~.chart.DEFAULT_CHART`.

    ``members`` are tenant ids, ``(tenant_id, display name)`` pairs,
    ``{"tenant_id", "name"}`` dicts or :class:`Member`; each must already have
    synced data in ``store``.
    Members are expected to share the group's fiscal year: the P&L lines of
    each member's trial balance are its own year to date.
    """
    group_id = group_tenant_id(slug or name)
    if read_rows(store, group_id, "consolidation_group"):
        raise ConsolidationError(f"group {group_id} already exists")
    chart = validate_chart(chart or DEFAULT_CHART)
    stamp = now_utc(now)
    group = ConsolidationGroup(group_id, name.strip(), reporting_currency, int(fiscal_year_start_month),
                               chart.name, _members(store, members), created_by, stamp, created_by, stamp)
    _check_group(group)
    _write_chart(store, group_id, chart, created_by if chart is not DEFAULT_CHART else None)
    write_rows(store, group_id, "consolidation_group", _group_rows(group), {"action": "create"})
    return group


def load_group(store: SnapshotStore, group_id: str) -> ConsolidationGroup:
    rows = sorted(read_rows(store, group_id, "consolidation_group"), key=lambda r: r["member_index"])
    if not rows:
        raise ConsolidationError(f"no consolidation group {group_id}")
    first = rows[0]
    return ConsolidationGroup(
        group_id=group_id, name=first["name"], reporting_currency=first["reporting_currency"],
        fiscal_year_start_month=first["fiscal_year_start_month"], chart_name=first["chart_name"],
        members=tuple(Member(r["member_tenant_id"], r["member_name"]) for r in rows),
        created_by=first["created_by"], created_at=first["created_at"],
        updated_by=first["updated_by"], updated_at=first["updated_at"],
    )


def list_groups(store: SnapshotStore) -> list[ConsolidationGroup]:
    return [load_group(store, t) for t in store.tenants()
            if t.startswith(GROUP_PREFIX) and store.latest(t, "consolidation_group")]


def update_group(store: SnapshotStore, group_id: str, *, updated_by: str, name: str | None = None,
                 members=None, reporting_currency: str | None = None,
                 fiscal_year_start_month: int | None = None, now: datetime | None = None) -> ConsolidationGroup:
    """Change a group's name, members, reporting currency or fiscal year start.
    Mapping rules of a removed member stay stored but are no longer used."""
    group = load_group(store, group_id)
    group = ConsolidationGroup(
        group_id, (name if name is not None else group.name).strip(),
        reporting_currency if reporting_currency is not None else group.reporting_currency,
        int(fiscal_year_start_month) if fiscal_year_start_month is not None else group.fiscal_year_start_month,
        group.chart_name, _members(store, members) if members is not None else group.members,
        group.created_by, group.created_at, updated_by, now_utc(now))
    _check_group(group)
    write_rows(store, group_id, "consolidation_group", _group_rows(group), {"action": "update"})
    return group


# -- the chart -------------------------------------------------------------------------------------


def _write_chart(store: SnapshotStore, group_id: str, chart: StandardChart, by: str | None) -> None:
    ref = f"user:{by}" if by else f"yoraito:{chart.name}"
    rows = [{
        "tenant_id": group_id, "chart_name": chart.name, "code": a.code, "name": a.name,
        "classification": a.classification, "section": a.section, "role": a.role,
        "keywords": list(a.keywords), "source_ref": f"{ref}#{a.code}",
    } for a in chart.ordered()]
    write_rows(store, group_id, "standard_chart", rows, {"chart_name": chart.name})


def load_chart(store: SnapshotStore, group_id: str) -> StandardChart:
    rows = read_rows(store, group_id, "standard_chart")
    if not rows:
        raise ConsolidationError(f"no standard chart stored for {group_id}")
    return StandardChart(rows[0]["chart_name"], tuple(
        StandardAccount(r["code"], r["name"], r["section"], tuple(r["keywords"] or ()), r["role"],
                        r["classification"]) for r in rows))


def set_chart(store: SnapshotStore, group_id: str, chart: StandardChart, *, updated_by: str,
              now: datetime | None = None) -> StandardChart:
    """Replace the group's standard chart with ``chart`` after validating it.

    Mapping rules and elimination lines that point at codes the new chart
    lacks are kept; :func:`~.mapping.validate_mapping` lists them and
    consolidation refuses to run until they are fixed.
    """
    validate_chart(chart)
    group = load_group(store, group_id)
    _write_chart(store, group_id, chart, updated_by)
    if group.chart_name != chart.name:
        group = ConsolidationGroup(group_id, group.name, group.reporting_currency, group.fiscal_year_start_month,
                                   chart.name, group.members, group.created_by, group.created_at, updated_by,
                                   now_utc(now))
        write_rows(store, group_id, "consolidation_group", _group_rows(group), {"action": "set_chart"})
    return chart
