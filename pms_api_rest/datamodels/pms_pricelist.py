from marshmallow import fields

from odoo.addons.datamodel.core import Datamodel
from odoo.addons.datamodel.fields import NestedModel


class PmsPricelistSearch(Datamodel):
    _name = "pms.pricelist.search"
    pmsPropertyId = fields.Integer(required=False, allow_none=True)
    pmsPropertyIds = fields.List(fields.Integer(), required=False)
    saleChannelId = fields.Integer(required=False, allow_none=True)
    daily = fields.Boolean(required=False, allow_none=True)


class PmsPricelistDerivationInfo(Datamodel):
    """The rule of a pricelist computed from another one, read only.

    In the order the pricing engine applies it: ``base * (1 + percent / 100)``,
    rounded to ``rounding``, plus ``amount``, kept within the margins.
    """

    _name = "pms.pricelist.derivation.info"
    basePricelistId = fields.Integer(required=True, allow_none=False)
    percent = fields.Float(required=True, allow_none=False)
    amount = fields.Float(required=True, allow_none=False)
    rounding = fields.Float(required=False, allow_none=True)
    minMargin = fields.Float(required=False, allow_none=True)
    maxMargin = fields.Float(required=False, allow_none=True)


class PmsPricelistInfo(Datamodel):
    _name = "pms.pricelist.info"
    id = fields.Integer(required=False, allow_none=True)
    name = fields.String(required=False, allow_none=True)
    cancelationRuleId = fields.Integer(required=False, allow_none=True)
    defaultAvailabilityPlanId = fields.Integer(required=False, allow_none=True)
    pmsPropertyIds = fields.List(fields.Integer(required=False, allow_none=True))
    saleChannelIds = fields.List(fields.Integer(required=False, allow_none=True))
    # Set when the pricelist is computed from another one by a single rule
    derivation = NestedModel(
        "pms.pricelist.derivation.info", required=False, allow_none=True
    )
