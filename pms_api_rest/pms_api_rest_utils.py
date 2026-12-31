from odoo import _
from odoo.exceptions import AccessDenied
from odoo.http import request


def url_image_pms_api_rest(model, record_id, field):
    pms_api_check_access(
        user=request.env.user, records=request.env[model].sudo().browse(record_id)
    )
    rt_image_attach = (
        request.env["ir.attachment"]
        .sudo()
        .search(
            [
                ("res_model", "=", model),
                ("res_id", "=", record_id),
                ("res_field", "=", field),
            ]
        )
    )
    if rt_image_attach and not rt_image_attach.access_token:
        rt_image_attach.generate_access_token()
    result = (
        request.env["ir.config_parameter"].sudo().get_param("web.base.url")
        + "/web/image/%s?access_token=%s"
        % (rt_image_attach.id, rt_image_attach.access_token)
        if rt_image_attach
        else False
    )
    return result if result else ""


def precheckin_share_url(env, kind, record_id, token, lang=None):
    """Shareable URL of a pre-check-in link, or ``""`` when unavailable.

    ``roomdoo_precheckin_share`` owns the ``/share`` route, so it is asked
    rather than having this module build a path it does not own, on an origin
    that is not even the same one the SPA runs on. It is an optional module,
    hence the registry lookup instead of a dependency.

    ``lang`` is a folio language, i.e. a plain ``res.lang`` code such as
    ``es_ES``; the share module narrows it to the segment its route accepts and
    drops whatever it does not recognise, so it is handed over as it is.
    """
    model_name = "roomdoo.precheckin.share"
    if model_name not in env:
        return ""
    return env[model_name].get_public_share_url(
        kind, record_id, token, lang_segment=lang
    )


# PMS roles whose holders manage prices and restrictions at their properties.
PMS_API_PRICE_MANAGER_ROLES = ("manager", "revenue")


def pms_api_check_internal_user(user):
    """Refuse price and restriction writes from accounts not meant to make them.

    The pricing and restriction endpoints write with ``sudo()``, so
    neither ``ir.model.access`` nor the record rules ever run: holding a
    ``jwt_api_pms`` token is enough to change real selling prices.

    Internal users may write. A portal account may only when it is an
    integration client (portal by construction, hence the
    ``pms_api_client`` exemption) or when it holds a PMS role that manages
    prices: hotel staff can be portal accounts too, since every internal
    user takes a licence on Enterprise. Receptionists and portal accounts
    without a role stay out.
    """
    if (
        user.share
        and not user.pms_api_client
        and user.pms_api_user_role not in PMS_API_PRICE_MANAGER_ROLES
    ):
        raise AccessDenied(
            _("Your user is not allowed to modify prices and restrictions.")
        )


def pms_api_check_access(user, records=False):
    if not records or user.has_group("base.group_public"):
        return
    # Property access check
    if records._name == "pms.property":
        record_ids = records.ids
        user_property_ids = user.pms_property_ids.ids
        if not all(record_id in user_property_ids for record_id in record_ids):
            properties_not_allowed = records.filtered(
                lambda record: record.id not in user_property_ids
            )
            raise AccessDenied(
                _("You are not allowed to access these properties. %s")
                % properties_not_allowed.mapped("name")
            )
    elif hasattr(records, "pms_property_id"):
        pms_property_ids = [
            record.pms_property_id.id for record in records if record.pms_property_id
        ]
        if pms_property_ids:
            user_property_ids = user.pms_property_ids.ids
            if not any(prop_id in user_property_ids for prop_id in pms_property_ids):
                properties_not_allowed = records.filtered(
                    lambda record: record.pms_property_id.id not in user_property_ids
                )
                raise AccessDenied(
                    _("You are not allowed to access this properties. %s")
                    % properties_not_allowed.mapped("pms_property_id.name")
                )
    elif hasattr(records, "pms_property_ids"):
        pms_property_ids = [
            prop_id for record in records for prop_id in record.pms_property_ids.ids
        ]
        if pms_property_ids:
            user_property_ids = user.pms_property_ids.ids
            if not any(prop_id in user_property_ids for prop_id in pms_property_ids):
                properties_not_allowed = records.filtered(
                    lambda record: any(
                        prop_id not in user_property_ids
                        for prop_id in record.pms_property_ids.ids
                    )
                )
                raise AccessDenied(
                    _("You are not allowed to access this properties. %s")
                    % properties_not_allowed.mapped("pms_property_ids.name")
                )
    # Other access check
    # ...
