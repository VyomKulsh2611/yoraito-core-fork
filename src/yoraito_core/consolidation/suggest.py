"""Deterministic mapping suggestions: no AI, the same input always gives the
same suggestion, and every suggestion says why.

Two steps:

1. **Section from the account type.** Each source system names its account
   types differently (QuickBooks "Accounts Receivable", Xero "CURRENT", Zoho
   "accounts_receivable"); a table per system turns the type into a section of
   the standard chart (:data:`TYPE_SECTIONS`). An unknown type falls back to
   the account's classification plus words in the type ("fixed", "long term",
   "cost", "other") at lower confidence. If the type's section disagrees with
   the account's classification, the classification wins, also at lower
   confidence.
2. **Account within the section** by name and code. Each candidate scores its
   strongest piece of evidence:

   ========================================================  ========
   evidence                                                  score
   ========================================================  ========
   the name equals the standard name or one of its keywords  1.00
   the name contains a keyword                               0.90
   the account code equals the standard code                 0.85
   the account type contains a keyword ("Bank", "stock")     0.80
   name similarity s >= 0.6 (token overlap, difflib)         0.85 * s
   ========================================================  ========

   plus 0.05 when the type also contains one of its keywords, 0.05 when the
   code also equals the standard code, or 0.03 when the code shares its first
   two digits with it (capped at 1.0). Between equal scores the longer
   keyword wins ("intercompany payable" over "payable"), then the lower code.
   A section with a single account gives it at least 0.90; when nothing
   scores 0.5, the section default gets 0.50.

Confidence is the section step's confidence (1.0 from a known type, 0.9 for
an ambiguous type, 0.7 from the classification, 0.4 with neither) times the
account step's score, rounded half up to two places. An account with neither
a known type nor a classification is compared with the whole chart and gets
no suggestion unless its name scores at least 0.8.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from difflib import SequenceMatcher

from .chart import SECTION, StandardAccount, StandardChart
from .sources import SourceAccount

# source_system -> normalized account type -> (section, confidence)
TYPE_SECTIONS: dict[str, dict[str, tuple[str, float]]] = {
    "quickbooks": {
        "bank": ("current_assets", 1.0), "accountsreceivable": ("current_assets", 1.0),
        "othercurrentasset": ("current_assets", 1.0), "fixedasset": ("fixed_assets", 1.0),
        "otherasset": ("other_assets", 1.0), "accountspayable": ("current_liabilities", 1.0),
        "creditcard": ("current_liabilities", 1.0), "othercurrentliability": ("current_liabilities", 1.0),
        "longtermliability": ("long_term_liabilities", 1.0), "equity": ("equity", 1.0),
        "income": ("revenue", 1.0), "otherincome": ("other_income", 1.0), "costofgoodssold": ("cogs", 1.0),
        "expense": ("operating_expenses", 1.0), "otherexpense": ("other_expenses", 1.0),
    },
    "xero": {
        "bank": ("current_assets", 1.0), "current": ("current_assets", 1.0), "inventory": ("current_assets", 1.0),
        "prepayment": ("current_assets", 1.0), "fixed": ("fixed_assets", 1.0), "noncurrent": ("other_assets", 1.0),
        "currliab": ("current_liabilities", 1.0), "paygliability": ("current_liabilities", 1.0),
        "superannuationliability": ("current_liabilities", 1.0),
        # Xero's plain LIABILITY does not say current or long-term.
        "liability": ("current_liabilities", 0.9), "termliab": ("long_term_liabilities", 1.0),
        "equity": ("equity", 1.0), "revenue": ("revenue", 1.0), "sales": ("revenue", 1.0),
        "otherincome": ("other_income", 1.0), "directcosts": ("cogs", 1.0), "expense": ("operating_expenses", 1.0),
        "overheads": ("operating_expenses", 1.0), "depreciatn": ("operating_expenses", 1.0),
        "wagesexpense": ("operating_expenses", 1.0), "superannuationexpense": ("operating_expenses", 1.0),
    },
    "zoho": {
        **{t: ("current_assets", 1.0) for t in ("cash", "bank", "accountsreceivable", "othercurrentasset", "stock",
                                                "paymentclearing", "prepaidcard", "inputtax")},
        "fixedasset": ("fixed_assets", 1.0),
        **{t: ("other_assets", 1.0) for t in ("otherasset", "intangibleasset", "noncurrentasset")},
        **{t: ("current_liabilities", 1.0) for t in ("accountspayable", "creditcard", "othercurrentliability",
                                                     "outputtax", "overseastaxpayable", "taxpayable")},
        **{t: ("long_term_liabilities", 1.0) for t in ("longtermliability", "noncurrentliability",
                                                       "otherliability")},
        "equity": ("equity", 1.0), "income": ("revenue", 1.0), "otherincome": ("other_income", 1.0),
        "costofgoodssold": ("cogs", 1.0), "expense": ("operating_expenses", 1.0),
        "otherexpense": ("other_expenses", 1.0),
    },
}
SYSTEM_NAMES = {"quickbooks": "QuickBooks", "xero": "Xero", "zoho": "Zoho"}

_WORDS = re.compile(r"[a-z0-9]+")
_STOP = {"and", "of", "the", "for", "to", "a", "an", "in", "on", "at", "account", "acct", "ac"}


def type_key(account_type: str | None) -> str:
    return "".join(_WORDS.findall((account_type or "").lower()))


def _stem(word: str) -> str:
    if len(word) > 3 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def tokens(text: str | None) -> list[str]:
    """Lower-case words without stop words, plural ``s`` dropped ("Salaries" -> "salary")."""
    text = (text or "").lower().replace("'", "").replace(chr(0x2019), "")  # straight or curly apostrophe
    words = (_stem(w) for w in _WORDS.findall(text))
    return [w for w in words if w not in _STOP]


def _contains(haystack: list[str], needle: list[str]) -> bool:
    n = len(needle)
    return n > 0 and any(haystack[i:i + n] == needle for i in range(len(haystack) - n + 1))


def similarity(a: str | None, b: str | None) -> float:
    """The larger of token overlap (Jaccard) and difflib's ratio on the normalized names."""
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    jaccard = len(set(ta) & set(tb)) / len(set(ta) | set(tb))
    return max(jaccard, SequenceMatcher(None, " ".join(ta), " ".join(tb)).ratio())


@dataclass(frozen=True)
class Suggestion:
    standard_code: str
    confidence: float
    reason: str


def _section_for(account: SourceAccount) -> tuple[str | None, float, str]:
    system = SYSTEM_NAMES.get(account.source_system, account.source_system)
    found = TYPE_SECTIONS.get(account.source_system, {}).get(type_key(account.account_type))
    if found is not None:
        section, confidence = found
        if account.classification is None or SECTION[section].classification == account.classification:
            note = "" if confidence == 1.0 else " (the type does not say which)"
            return section, confidence, f"{system} type {account.account_type!r} -> {SECTION[section].title}{note}"
    words = " ".join(tokens(account.account_type))
    cls = account.classification
    if cls is None:
        return None, 0.4, "account type and classification unknown"
    if cls == "Asset":
        section = ("fixed_assets" if any(w in words for w in ("fixed", "property", "equipment")) else
                   "other_assets" if any(w in words for w in ("noncurrent", "non current", "intangible",
                                                               "other asset", "long term")) else "current_assets")
    elif cls == "Liability":
        section = ("long_term_liabilities" if any(w in words for w in ("long", "term", "noncurrent", "non current"))
                   else "current_liabilities")
    elif cls == "Equity":
        section = "equity"
    elif cls == "Revenue":
        section = "other_income" if "other" in words else "revenue"
    else:
        section = ("cogs" if any(w in words for w in ("cost", "direct")) else
                   "other_expenses" if "other" in words else "operating_expenses")
    what = f"type {account.account_type!r} unknown" if account.account_type else "no account type"
    return section, 0.7, f"{system} {what}; {cls} -> {SECTION[section].title}"


def _keyword_in(words: list[str], candidate: StandardAccount) -> tuple[int, str] | None:
    """The longest of the candidate's keywords found in ``words``, as ``(length, keyword)``."""
    hits = [(len(" ".join(tokens(k))), k) for k in candidate.keywords if _contains(words, tokens(k))]
    return max(hits) if hits else None


def _score(account: SourceAccount, candidate: StandardAccount) -> tuple[float, int, str]:
    """``(score, specificity, reason)`` for one candidate; specificity breaks ties
    between keyword matches (a longer keyword is the more specific one)."""
    name = tokens(account.account_name)
    in_name = _keyword_in(name, candidate)
    in_type = _keyword_in(tokens(account.account_type), candidate)
    code = (account.account_code or "").strip()
    same_code = code == candidate.code
    options = []
    if name and (name == tokens(candidate.name) or any(name == tokens(k) for k in candidate.keywords)):
        options.append((1.0, 99, "name matches"))
    if in_name:
        options.append((0.9, in_name[0], f"name contains {in_name[1]!r}"))
    if same_code:
        options.append((0.85, 0, f"account code {code}"))
    if in_type:
        options.append((0.8, in_type[0], f"type contains {in_type[1]!r}"))
    sim = similarity(account.account_name, candidate.name)
    if sim >= 0.6:
        options.append((round(0.85 * sim, 4), 0, f"name similar ({sim:.2f})"))
    if not options:
        return (0.0, 0, "")
    score, specificity, reason = max(options, key=lambda o: (o[0], o[1]))
    notes = [f"{reason} -> {candidate.code} {candidate.name}"]
    if score < 1.0 and in_type and not reason.startswith("type"):
        score += 0.05
        notes.append(f"type contains {in_type[1]!r}")
    if score < 1.0 and same_code and not reason.startswith("account code"):
        score += 0.05
        notes.append(f"same code {code}")
    elif score < 1.0 and len(code) >= 2 and not same_code and code[:2] == candidate.code[:2]:
        score += 0.03
        notes.append(f"code {code} near {candidate.code}")
    return (min(1.0, round(score, 4)), specificity, "; ".join(notes))


def suggest_rule(account: SourceAccount, chart: StandardChart) -> Suggestion | None:
    """The standard account ``account`` most likely belongs to, or ``None``."""
    section, section_confidence, section_reason = _section_for(account)
    candidates = chart.in_section(section) if section else sorted(chart.accounts, key=lambda a: a.code)
    if not candidates:
        return None
    scored = sorted(((_score(account, c), c) for c in candidates), key=lambda sc: (-sc[0][0], -sc[0][1], sc[1].code))
    (score, _, reason), best = scored[0]
    if section is None:
        if score < 0.8:
            return None
    elif len(candidates) == 1 and score < 0.9:
        score, reason = 0.9, f"only account in {SECTION[section].title}: {best.code} {best.name}"
    elif score < 0.5:
        best = chart.section_default(section)
        score, reason = 0.5, f"no name or code match; section default {best.code} {best.name}"
    confidence = float((Decimal(str(section_confidence)) * Decimal(str(score))).quantize(Decimal("0.01"),
                                                                                       ROUND_HALF_UP))
    return Suggestion(best.code, confidence, f"{section_reason}; {reason}")
