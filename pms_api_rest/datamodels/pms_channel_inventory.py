from marshmallow import fields

from odoo.addons.datamodel.core import Datamodel
from odoo.addons.datamodel.fields import NestedModel


class PmsChannelInventorySearchParam(Datamodel):
    _name = "pms.channel.inventory.search.param"
    pmsPropertyId = fields.Integer(required=True, allow_none=False)
    dateFrom = fields.String(required=True, allow_none=False)
    dateTo = fields.String(required=True, allow_none=False)
    agencyIds = fields.List(fields.Integer(), required=False)
    saleChannelIds = fields.List(fields.Integer(), required=False)


class PmsChannelInventoryInfo(Datamodel):
    _name = "pms.channel.inventory.info"
    roomTypeId = fields.Integer(required=True, allow_none=False)
    date = fields.String(required=True, allow_none=False)
    agencyId = fields.Integer(required=False, allow_none=True)
    saleChannelId = fields.Integer(required=False, allow_none=True)
    quota = fields.Integer(required=True, allow_none=False)
    maxAvailability = fields.Integer(required=True, allow_none=False)
    # Rooms the channel can sell that night: free rooms within its limits and
    # the general ones, with what it sold taken from its quota. Closing
    # restrictions of the plan are not applied.
    roomsOnSale = fields.Integer(required=False, allow_none=True)


class PmsChannelInventoryChange(Datamodel):
    _name = "pms.channel.inventory.change"
    agencyId = fields.Integer(required=False, allow_none=True)
    saleChannelId = fields.Integer(required=False, allow_none=True)
    roomTypeIds = fields.List(fields.Integer(), required=True)
    dateFrom = fields.String(required=True, allow_none=False)
    dateTo = fields.String(required=True, allow_none=False)
    # ISO weekdays, 1 for Monday. Empty or missing: every night of the range.
    weekdays = fields.List(fields.Integer(), required=False)
    # Left out or null: that value does not change.
    quota = fields.Integer(required=False, allow_none=True)
    maxAvailability = fields.Integer(required=False, allow_none=True)


class PmsChannelInventoryChanges(Datamodel):
    _name = "pms.channel.inventory.changes"
    pmsPropertyId = fields.Integer(required=True, allow_none=False)
    changes = fields.List(NestedModel("pms.channel.inventory.change"))
