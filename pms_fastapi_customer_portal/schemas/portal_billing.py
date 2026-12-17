from enum import Enum

from odoo.addons.pms_fastapi.schemas.base import PmsBaseModel


class PortalBillingLock(str, Enum):
    """Why the billing data of a folio can no longer be changed."""

    checkedOut = "checkedOut"
    invoiced = "invoiced"


class PortalBillingRecipient(PmsBaseModel):
    """Someone the folio may be invoiced to. Only the name is told: anyone
    with the link reads the list.

    Without a document to be invoiced with, it cannot be chosen."""

    id: str
    name: str
    selectable: bool


class PortalBilling(PmsBaseModel):
    """Who the folio may be invoiced to, and the one the guest chose.

    An agency-invoiced folio is not available, and lists no one.
    """

    available: bool
    lock: PortalBillingLock | None
    recipients: list[PortalBillingRecipient]
    recipientId: str | None

    @classmethod
    def unavailable(cls):
        return cls(available=False, lock=None, recipients=[], recipientId=None)


class PortalFiscalDocumentType(PmsBaseModel):
    code: str


class PortalFiscalDocumentTypes(PmsBaseModel):
    items: list[PortalFiscalDocumentType]
