"""TallyPrime connector (XML over HTTP to the TallyPrime on the user's PC)."""

from .client import TallyClient, TallyCompanyNotOpen, TallyError, TallyResponseError, TallyUnavailable
from .connector import TallyCompanySettings, TallyConnector, tenant_id_for

__all__ = ["TallyClient", "TallyCompanyNotOpen", "TallyError", "TallyResponseError", "TallyUnavailable",
           "TallyCompanySettings", "TallyConnector", "tenant_id_for"]
