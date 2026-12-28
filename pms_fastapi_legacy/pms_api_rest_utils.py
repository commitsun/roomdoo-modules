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
        + f"/web/image/{rt_image_attach.id}"
        f"?access_token={rt_image_attach.access_token}"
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


def pms_api_render_mail(template, res_ids, fields):
    """The asked fields of the template rendered on the records, the body
    under ``body``, as the mail composer of the previous version gave them:
    an id gives the values of its record and a list of ids, the values of
    each record by id."""
    single = isinstance(res_ids, int)
    ids = [res_ids] if single else res_ids
    rendered = template._generate_template(ids, fields)
    values = {}
    for res_id in ids:
        res_values = {
            field: value
            for field, value in rendered[res_id].items()
            if field in fields and value
        }
        res_values["body"] = res_values.pop("body_html", "")
        values[res_id] = res_values
    return values[ids[0]] if single else values


def pms_api_check_access(user, records=False):
    if not records or user.has_group("base.group_public"):
        return
    # A payment is no longer a journal entry: its property is the one of the
    # entry it posts.
    if records._name == "account.payment":
        records = records.move_id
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
