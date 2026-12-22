from enum import Enum

from pydantic import model_validator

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


class PortalBillingRecipientInput(PmsBaseModel):
    """The company or person to add. Every field is checked by the portal,
    which answers each missing one as a field error."""

    name: str | None = None
    fiscalDocumentType: str | None = None
    fiscalDocumentNumber: str | None = None
    street: str | None = None
    zipCode: str | None = None
    city: str | None = None
    countryId: int | None = None
    stateId: int | None = None


class PortalBillingUpdate(PmsBaseModel):
    """Someone listed, or a company or person to add."""

    recipientId: str | None = None
    other: PortalBillingRecipientInput | None = None

    @model_validator(mode="after")
    def _check_single_choice(self):
        if self.recipientId is not None and self.other is not None:
            raise ValueError("Send either recipientId or other, not both")
        return self


class PortalFiscalDocumentType(PmsBaseModel):
    code: str


class PortalFiscalDocumentTypes(PmsBaseModel):
    items: list[PortalFiscalDocumentType]
