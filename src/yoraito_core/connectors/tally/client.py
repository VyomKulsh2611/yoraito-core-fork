"""TallyPrime client: XML over HTTP to the TallyPrime running on the user's PC.

Facts from Tally's documentation (help.tallysolutions.com, checked 11 Nov 2026):

* TallyPrime answers XML over HTTP once its HTTP server is enabled; the
  default port is 9000 and the endpoint is ``http://<host>:9000``
  (https://help.tallysolutions.com/xml-interface/). TallyPrime must be running
  on that port and at least one company must be loaded (Company > Select)
  (https://help.tallysolutions.com/pre-requisites-for-integrations/). The two
  pages give different menu paths for the setting (F1 Help > Settings >
  Advanced Configuration; Exchange > Data Synchronization, "TallyPrime acts
  as" Server or Both, Port), so the error message names both.
* Requests are HTTP POSTs whose body is the XML message; UTF-8 is the default
  content type, UTF-16 and ASCII are also accepted. Responses carry
  ``HEADER/STATUS`` (1 success, 0 failure; the prerequisites page also lists -1)
  (pre-requisites-for-integrations).
* A message is an ``ENVELOPE`` with a ``HEADER`` (``VERSION``,
  ``TALLYREQUEST`` Export/Import/Execute, ``TYPE`` Data/Collection/Object/
  Function, ``ID``) and a ``BODY/DESC`` holding ``STATICVARIABLES``
  (``SVCURRENTCOMPANY``, ``SVFROMDATE``, ``SVTODATE``, ``SVEXPORTFORMAT`` =
  ``$$SysName:XML``) and optional inline ``TDL``
  (https://help.tallysolutions.com/understanding-tally-xml-tags/).
* A collection defined inline (``COLLECTION NAME=.. ISINITIALIZE="Yes"`` with
  ``TYPE`` and ``NATIVEMETHOD``) is exported with ``TYPE`` Collection; the
  response is ``BODY/DATA/COLLECTION`` holding one element per object, named
  after the object type, e.g. ``<LEDGER NAME=".." RESERVEDNAME="">
  <OPENINGBALANCE TYPE="Amount">5000.00</OPENINGBALANCE>``
  (Case Study I, https://help.tallysolutions.com/article/DeveloperReference/integration-capabilities/case_study_1.htm).
* Vouchers for a period: export the report ``DayBook`` with ``SVFROMDATE`` and
  ``SVTODATE`` (https://help.tallysolutions.com/sample-xml/, "Gathering data").
  The page shows the request, not the response; it says exported vouchers use
  the same tags as the import format (``VOUCHER``, ``DATE``,
  ``VOUCHERTYPENAME``, ``ALLLEDGERENTRIES.LIST``, ...), so the parser looks for
  ``VOUCHER`` elements wherever they sit in the response.
* Errors come back as ``STATUS`` 0 with the reason in ``LINEERROR`` or as the
  text of ``DATA`` (sample-xml, "Examples of few possible errors").

Where the documentation is unclear:

* Date format: the variables table on the sample-xml page says ``SVFROMDATE``
  and ``SVTODATE`` take a "Uni date" ``YYYYMMDD``; the request samples on the
  same page send ``1-Apr-2016``. This client sends ``YYYYMMDD`` (the format of
  every date Tally exports and imports) with ``TYPE="Date"``.
* The answer when ``SVCURRENTCOMPANY`` names a company that is not open is
  not documented. The connector lists the open companies first and stops with
  :class:`TallyCompanyNotOpen` instead of relying on that message; a
  ``LINEERROR`` that names ``SVCurrentCompany`` is mapped to the same error.

Not documented, handled defensively: Tally can emit character references XML
1.0 forbids (``&#4;``) and control characters, which are stripped before
parsing; a response with a UTF-16 byte-order mark is decoded as UTF-16;
namespace prefixes such as ``UDF:`` are flattened so an undeclared prefix
cannot break parsing.

Tally serves one request at a time, so this client sends requests one after
another (a lock), and the connector asks for vouchers a month at a time.
"""

from __future__ import annotations

import codecs
import re
import threading
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from datetime import date
from xml.sax.saxutils import escape, quoteattr

import httpx

DEFAULT_HOST = "localhost"
DEFAULT_PORT = 9000


class TallyError(Exception):
    """Base class for everything that can go wrong talking to TallyPrime."""


class TallyUnavailable(TallyError):
    """Nothing answered at the configured host and port, or it did not answer in time."""


class TallyCompanyNotOpen(TallyError):
    """TallyPrime is running but the configured company is not open in it."""


class TallyResponseError(TallyError):
    """TallyPrime (or whatever answered) sent something that is not a usable Tally response."""


# -- parsing ----------------------------------------------------------------------------------

_CHAR_REF = re.compile(r"&#([xX][0-9A-Fa-f]+|[0-9]+);")
_FORBIDDEN = (*range(0x09), 0x0B, 0x0C, *range(0x0E, 0x20), 0xFFFE, 0xFFFF)  # raw characters XML 1.0 forbids
_CONTROL = re.compile("[%s]" % "".join(re.escape(chr(c)) for c in _FORBIDDEN))
_BARE_AMP = re.compile(r"&(?!(?:#[0-9]+|#[xX][0-9A-Fa-f]+|[A-Za-z_][\w.-]*);)")
_NS_DECL = re.compile(r"""\s+xmlns(?::[\w.-]+)?\s*=\s*(?:"[^"]*"|'[^']*')""")
_PREFIXED_TAG = re.compile(r"<(/?)([A-Za-z_][\w.-]*):([A-Za-z_][\w.-]*)")
_DECLARATION = re.compile(r"^\s*<\?xml[^>]*\?>")
_DTD = re.compile(r"<!(?:DOCTYPE|ENTITY)", re.IGNORECASE)


def _xml_char(code: int) -> bool:
    return code in (0x9, 0xA, 0xD) or 0x20 <= code <= 0xD7FF or 0xE000 <= code <= 0xFFFD or 0x10000 <= code <= 0x10FFFF


def _char_ref(match: re.Match) -> str:
    ref = match.group(1)
    code = int(ref[1:], 16) if ref[0] in "xX" else int(ref)
    return match.group(0) if _xml_char(code) else ""


def sanitize(text: str) -> str:
    """Make Tally's output parseable: drop characters XML 1.0 forbids (raw or as
    ``&#4;``-style references), escape stray ``&``, flatten namespace prefixes."""
    text = _CHAR_REF.sub(_char_ref, text)
    text = _CONTROL.sub("", text)
    text = _BARE_AMP.sub("&amp;", text)
    text = _NS_DECL.sub("", text)
    return _PREFIXED_TAG.sub(lambda m: f"<{m.group(1)}{m.group(2)}.{m.group(3)}", text)


def decode(content: bytes) -> str:
    if content.startswith(codecs.BOM_UTF8):
        return content[3:].decode("utf-8", "replace")
    if content.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return content.decode("utf-16", "replace")
    if len(content) >= 2 and content[0] != 0 and content[1] == 0:
        return content.decode("utf-16-le", "replace")
    if len(content) >= 2 and content[0] == 0 and content[1] != 0:
        return content.decode("utf-16-be", "replace")
    return content.decode("utf-8", "replace")


def parse(content: bytes) -> ET.Element:
    """Parse a Tally response into an element tree, or raise :class:`TallyResponseError`."""
    text = _DECLARATION.sub("", sanitize(decode(content))).strip()
    if not text:
        raise TallyResponseError("TallyPrime sent an empty response")
    if _DTD.search(text):
        raise TallyResponseError("refusing a response with a DOCTYPE or ENTITY declaration")
    try:
        return ET.fromstring(text)
    except ET.ParseError as exc:
        raise TallyResponseError(f"the response is not valid XML ({exc}); first bytes: {text[:120]!r}") from exc


def check(root: ET.Element, company: str | None = None) -> ET.Element:
    """Raise if ``root`` is not a successful Tally export response."""
    if root.tag.upper() != "ENVELOPE":
        raise TallyResponseError(f"expected a Tally ENVELOPE, got <{root.tag}>; is this TallyPrime's port?")
    status = (root.findtext("HEADER/STATUS") or "").strip()
    errors = [e.text.strip() for e in root.iter("LINEERROR") if e.text and e.text.strip()]
    if not errors and status in ("", "1"):
        return root
    message = "; ".join(errors)
    if not message:
        data = root.find("BODY/DATA")
        message = " ".join((data.itertext() if data is not None else [])).strip() or f"STATUS {status}"
    if "svcurrentcompany" in message.lower():
        raise TallyCompanyNotOpen(f"TallyPrime could not select the company {company!r}: {message}. "
                                  "Open it in TallyPrime (Company > Select).")
    raise TallyResponseError(f"TallyPrime refused the request: {message[:300]}")


# -- requests ---------------------------------------------------------------------------------


def tally_date(day: date) -> str:
    return f"{day:%Y%m%d}"


def _static_variables(company: str | None, from_date: date | None, to_date: date | None,
                      extra: dict[str, str] | None = None) -> str:
    parts = ["<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>"]
    if company:
        parts.append(f"<SVCURRENTCOMPANY>{escape(company)}</SVCURRENTCOMPANY>")
    if from_date:
        parts.append(f'<SVFROMDATE TYPE="Date">{tally_date(from_date)}</SVFROMDATE>')
    if to_date:
        parts.append(f'<SVTODATE TYPE="Date">{tally_date(to_date)}</SVTODATE>')
    for name, value in (extra or {}).items():
        parts.append(f"<{name}>{escape(value)}</{name}>")
    return "<STATICVARIABLES>" + "".join(parts) + "</STATICVARIABLES>"


def collection_request(name: str, object_type: str, methods: Iterable[str], company: str | None = None,
                       from_date: date | None = None, to_date: date | None = None) -> str:
    """Export of a collection defined inline, as in Tally's Case Study I."""
    native = "".join(f"<NATIVEMETHOD>{escape(m)}</NATIVEMETHOD>" for m in methods)
    return (
        "<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Collection</TYPE>"
        f"<ID>{escape(name)}</ID></HEADER><BODY><DESC>{_static_variables(company, from_date, to_date)}"
        f"<TDL><TDLMESSAGE><COLLECTION NAME={quoteattr(name)} ISINITIALIZE=\"Yes\"><TYPE>{escape(object_type)}</TYPE>"
        f"{native}</COLLECTION></TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>"
    )


def report_request(report: str, company: str | None = None, from_date: date | None = None,
                   to_date: date | None = None, extra: dict[str, str] | None = None) -> str:
    """Export of one of Tally's own reports (``TYPE`` Data, ``ID`` the report name)."""
    return (
        "<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Data</TYPE>"
        f"<ID>{escape(report)}</ID></HEADER><BODY><DESC>{_static_variables(company, from_date, to_date, extra)}"
        "</DESC></BODY></ENVELOPE>"
    )


def collection_objects(root: ET.Element, object_type: str) -> list[ET.Element]:
    """The objects of an exported collection: the children of ``COLLECTION``,
    or, if Tally wrapped them differently, every element named after the type."""
    collection = root.find(".//COLLECTION")
    if collection is not None:
        return list(collection)
    return list(root.iter(object_type.upper()))


class TallyClient:
    """Talks to one company in one TallyPrime. Connection settings are the host,
    the port and the company's name as TallyPrime shows it; there are no secrets."""

    def __init__(self, company: str, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                 http: httpx.Client | None = None, timeout: float = 300.0, pause: float = 0.0,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        if not company or not company.strip():
            raise ValueError("the Tally company name is required")
        if not re.fullmatch(r"[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\]", host or ""):
            raise ValueError(f"not a host name or IP address: {host!r}")
        if not 1 <= int(port) <= 65535:
            raise ValueError(f"not a TCP port: {port!r}")
        self.company = company.strip()
        self.host = host
        self.port = int(port)
        # trust_env=False: a proxy set in the environment must not carry requests meant for the local Tally.
        self.http = http or httpx.Client(trust_env=False)
        self.timeout = timeout
        self.pause = pause  # seconds between requests, to leave TallyPrime room for its user
        self.sleep = sleep
        self._lock = threading.Lock()
        self._last: float | None = None

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def post(self, body: str, company: str | None = None) -> ET.Element:
        """Send one XML request and return the checked response."""
        with self._lock:
            if self.pause and self._last is not None:
                wait = self.pause - (time.monotonic() - self._last)
                if wait > 0:
                    self.sleep(wait)
            try:
                response = self.http.post(self.base_url, content=body.encode("utf-8"), timeout=self.timeout,
                                          headers={"Content-Type": "text/xml;charset=utf-8"})
            except httpx.TimeoutException as exc:
                raise TallyUnavailable(
                    f"TallyPrime at {self.base_url} did not answer within {self.timeout:g} seconds. It answers one "
                    "request at a time and can be busy with a large report; try again, or a shorter period."
                ) from exc
            except httpx.TransportError as exc:
                raise TallyUnavailable(
                    f"Nothing answered at {self.base_url}. Check that TallyPrime is running, that it acts as a "
                    "server ('TallyPrime acts as' Server or Both, under F1 Help > Settings > Connectivity or "
                    "Advanced Configuration, or Exchange > Data Synchronization) and that the port set there is "
                    f"{self.port}."
                ) from exc
            finally:
                self._last = time.monotonic()
        if response.status_code != 200:
            raise TallyResponseError(f"{self.base_url} answered HTTP {response.status_code}; TallyPrime answers "
                                     "200. Is the port the one set in TallyPrime's Connectivity settings?")
        return check(parse(response.content), company)

    # -- exports ----------------------------------------------------------------------------

    def companies(self) -> list[ET.Element]:
        """The companies open (loaded) in TallyPrime."""
        root = self.post(collection_request("Yoraito Companies", "Company",
                                            ("Name", "GUID", "BooksFrom", "StartingFrom", "BaseCurrencySymbol")))
        return collection_objects(root, "Company")

    def collection(self, object_type: str, methods: Iterable[str], from_date: date | None = None,
                   to_date: date | None = None) -> list[ET.Element]:
        """Every object of ``object_type`` (Group, Ledger, VoucherType, ...) in the company."""
        body = collection_request(f"Yoraito {object_type}", object_type, methods, self.company, from_date, to_date)
        return collection_objects(self.post(body, self.company), object_type)

    def day_book(self, start: date, end: date) -> list[ET.Element]:
        """The vouchers dated ``start``..``end`` (Tally's Day Book report)."""
        root = self.post(report_request("DayBook", self.company, start, end), self.company)
        return list(root.iter("VOUCHER"))
