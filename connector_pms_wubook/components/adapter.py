# Copyright 2021 Eric Antones <eantones@nuobit.com>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import datetime
import hashlib
import logging
import random
import xmlrpc.client
from contextlib import contextmanager, nullcontext

from odoo import fields
from odoo.exceptions import ValidationError

from odoo.addons.component.core import AbstractComponent
from odoo.addons.connector_pms.components.adapter import ChannelAdapterError
from odoo.addons.queue_job.exception import RetryableJobError

_logger = logging.getLogger(__name__)

# Logged instead of a call while exports are disabled. Nothing reached Wubook,
# so these rows do not count towards the anti-flood limit.
EXPORT_DISABLED_RESPONSE = "Export disabled"


class ChannelAdapterConcurrentCallError(ChannelAdapterError, RetryableJobError):
    """Another call to WuBook for the same property is running, so the call
    is not made (another job holds the property lock) or WuBook rejected it.

    It is transient, so the job is retried later. It is still a
    ``ChannelAdapterError`` so that the cleanup done around adapter calls
    (e.g. deleting a half-created plan) keeps running.
    """

    def __init__(self, message, seconds=None):
        super().__init__(message)
        self.seconds = seconds


# TODO: move this auxiliary class to a library or connector_pms adapter
class ChannelCallControl:
    # https://tdocs.wubook.net/wired/policies.html#anti-flood-policies
    def __init__(self, obj, funcname, args):
        self.obj = obj
        self.funcname = funcname
        self.args = args
        self.method = self.obj.env["channel.backend.method"].search(
            [
                ("name", "=", funcname),
                (
                    "backend_type_id",
                    "=",
                    self.obj.backend_record.backend_type_id.id,
                ),
            ]
        )
        if not self.method:
            self.method = self.obj.env["channel.backend.method"].create(
                {
                    "name": funcname,
                    "backend_type_id": self.obj.backend_record.backend_type_id.id,
                }
            )
        self.exec_timestamp = fields.Datetime.now()

    def check(self):
        """Enforce the anti-flood limit before making the call."""
        if self.method.max_calls <= 0 or self.method.time_window <= 0:
            return
        window_start = self.exec_timestamp - datetime.timedelta(
            seconds=self.method.time_window
        )
        domain = [
            # ``channel.backend.log.backend_id`` points at the generic
            # ``channel.backend``, which is what ``add_result`` writes.
            # Counting with the vendor backend id never matched a row,
            # so the rate limit never fired.
            ("backend_id", "=", self.obj.backend_record.parent_id.id),
            ("method_id", "=", self.method.id),
            ("timestamp", ">=", window_start),
            ("response", "!=", EXPORT_DISABLED_RESPONSE),
        ]
        calls_int = self.obj.env["channel.backend.log"].search_count(domain)
        if calls_int >= self.method.max_calls:
            self._raise_over_limit(calls_int, domain)

    def _raise_over_limit(self, calls_int, domain):
        """Refuse the call, postponing it when there is a job to postpone.

        Being over the limit is a "not yet", not a "never": the oldest call in
        the window falls out of it on its own and the same call goes through.
        Inside a job that is a ``RetryableJobError``, which queue_job reschedules
        -- anything else, ``ValidationError`` included, marks the job failed for
        good, so a rate limiter would destroy the work it is meant to pace. For
        the same reason it does not spend the job's retries: being paced is not
        a failure.

        The delay is a range rather than the exact expiry, which queue_job draws
        from at random. Every job refused within the same window computes the
        same expiry, and they would all wake up together for a single free slot.

        Outside a job the caller is a person waiting on a button, and there is
        nothing to reschedule, so it stays a ``ValidationError``.
        """
        message = self.obj.env._(
            "Too many calls to '%(function)s': %(number)i in last %(minuts)i minutes",
            function=self.funcname,
            number=calls_int,
            minuts=self.method.time_window / 60,
        )
        if not self.obj.env.context.get("job_uuid"):
            raise ValidationError(message)
        wait = self._seconds_until_a_call_expires(domain)
        raise RetryableJobError(
            message,
            seconds=(wait, wait + self.method.time_window),
            ignore_retry=True,
        )

    def _seconds_until_a_call_expires(self, domain):
        """How long until the oldest call in the window leaves it.

        One second is added because the window boundary is inclusive: retrying
        at the exact expiry timestamp would still count that call.
        """
        oldest = self.obj.env["channel.backend.log"].search(
            domain, order="timestamp asc", limit=1
        )
        if not oldest:
            return self.method.time_window
        elapsed = (self.exec_timestamp - oldest.timestamp).total_seconds()
        return max(1, int(self.method.time_window - elapsed) + 1)

    def add_result(self, res, data):
        self.obj.env["channel.backend.log"].create(
            {
                "backend_id": self.obj.backend_record.parent_id.id,
                "timestamp": self.exec_timestamp,
                "method_id": self.method.id,
                "arguments": self.args,
                "response_code": res,
                "response": data,
            }
        )


class ChannelWubookAdapter(AbstractComponent):
    _name = "channel.wubook.adapter"
    _inherit = ["channel.adapter", "base.channel.wubook.connector"]

    _id = "id"

    _date_format = "%d/%m/%Y"

    def __init__(self, environment):
        super().__init__(environment)

        self.url = self.backend_record.url
        self.username = self.backend_record.username
        self.password = self.backend_record.password
        self.apikey = self.backend_record.pkey
        self.permanent_token = self.backend_record.permanent_token
        self.property_code = self.backend_record.property_code

    def _property_lock_key(self):
        digest = hashlib.sha256(f"wubook:{self.property_code}".encode()).digest()
        return int.from_bytes(digest[:8], "big", signed=True)

    @contextmanager
    def _property_lock(self, funcname):
        """Hold a lock on the WuBook property during a call.

        WuBook allows a single concurrent call per property, and the jobs of
        a property in different channels (e.g. rules and avail) run in
        parallel. If another job is calling WuBook for the property, do not
        call it and retry the job later.

        The lock is held only during the call, so a long job does not block
        the other jobs of the property. It is a session lock, released right
        after the call: no SQL runs meanwhile, so the transaction can not be
        aborted before the release.
        """
        key = self._property_lock_key()
        self.env.cr.execute("SELECT pg_try_advisory_lock(%s)", (key,))
        if not self.env.cr.fetchone()[0]:
            _logger.info(
                "Another job is calling WuBook for property %s. %s delayed later.",
                self.property_code,
                funcname,
            )
            raise ChannelAdapterConcurrentCallError(
                f"Another job is calling WuBook for property {self.property_code}. "
                "The job will be retried later.",
                seconds=random.randint(10, 60),
            )
        try:
            yield
        finally:
            self.env.cr.execute("SELECT pg_advisory_unlock(%s)", (key,))

    def _exec(self, funcname, *args, pms_property=True):
        cc = ChannelCallControl(self, funcname, args)
        if self.backend_record.export_disabled:
            cc.add_result(1, EXPORT_DISABLED_RESPONSE)
            return False
        cc.check()
        s = xmlrpc.client.Server(self.url)
        # WuBook deprecated the acquire_token/release_token flow in favour of a
        # permanent token created in the Wired API section of the account. If the
        # backend has one configured, use it directly; otherwise fall back to the
        # legacy temporary token flow.
        if self.permanent_token:
            token = self.permanent_token
        else:
            res, token = s.acquire_token(self.username, self.password, self.apikey)
            if res:
                raise ChannelAdapterError(
                    self.env._("Error authorizing to endpoint. %(code)s", code=token)
                )
        if pms_property:
            args = (self.property_code, *args)
        func = getattr(s, funcname)
        try:
            _logger.info(
                f"Request to Wubook: {self.model._name}.{funcname}"
                f"({', '.join(map(repr, args))})"
            )
            try:
                lock = self._property_lock(funcname) if pms_property else nullcontext()
                with lock:
                    data = func(token, *args)
                if funcname == "get_channels_info":
                    res = 0
                else:
                    res, data = data
                cc.add_result(res, data)
            except xmlrpc.client.Fault as e:
                if e.faultCode == 8002:
                    raise ChannelAdapterError(
                        self.env._(
                            "Some of the resources (id's) not found on Backend "
                            "executing %(function)s(%(arguments)s). Probably they "
                            "have been "
                            "deleted from the Backend",
                            function=funcname,
                            arguments=str(args),
                        )
                    ) from e
                raise
            if res:
                # WuBook allows a single concurrent call per property and
                # rejects the overlapping ones. Retry the job later, with a
                # random delay so the jobs that collided do not collide again.
                if "too many concurrent calls" in str(data).lower():
                    _logger.info(
                        "WuBook rejected %s for property %s: too many "
                        "concurrent calls. Job delayed later.",
                        funcname,
                        self.property_code,
                    )
                    raise ChannelAdapterConcurrentCallError(
                        f"WuBook rejected {funcname} for property "
                        f"{self.property_code}: too many concurrent calls. "
                        "The job will be retried later.",
                        seconds=random.randint(10, 60),
                    )
                # TODO: rethink this and maybie put it to the UX
                # or better or both as a constant and reuse it on skip_item methods
                # or maybe it's not necessary to have this here although
                # it makes a confusing wubbok message clear with the actual
                # reason of the error
                # TODO: with many cases, try to infer a rule by export/import
                #  instead of function
                func_restrictions = {
                    # IMPORTS
                    # fetch_rooms_values(token, lcode, dfrom, dto[, rooms])
                    "fetch_rooms_values": (1, 1),
                    # EXPORTS
                    # update_avail(token, lcode, dfrom, rooms)
                    "update_avail": (1, 2),
                    # rplan_update_rplan_values(token, lcode, pid, dfrom, values)
                    "rplan_update_rplan_values": (2, 2),
                    # update_plan_prices(token, lcode, pid, dfrom, prices)
                    "update_plan_prices": (2, 2),
                }
                if funcname in func_restrictions:
                    arg_pos, max_past_date = func_restrictions[funcname]
                    dfrom = datetime.datetime.strptime(
                        args[arg_pos], self._date_format
                    ).date()

                    diff_days = (datetime.date.today() - dfrom).days
                    if diff_days > max_past_date:
                        raise ChannelAdapterError(
                            self.env._(
                                "Error executing function %(function)s with "
                                "params %(argumenst)s. %(values)s. "
                                "Wubook does not allow a 'dfrom' %(date)i days older",
                                function=funcname,
                                arguments=str(args),
                                values=str(data),
                                date=diff_days,
                            )
                        )
                raise ChannelAdapterError(
                    self.env._(
                        "Error executing function %(function)s "
                        "with params %(arguments)s. %(values)s",
                        function=funcname,
                        arguments=str(args),
                        values=str(data),
                    )
                )
            return data
        finally:
            # Permanent tokens must not be released; only temporary tokens
            # acquired via acquire_token are released here.
            # TODO: reutilize token on multiple calls acoording the limits
            #   https://tdocs.wubook.net/wired/policies.html#token-limits
            if not self.permanent_token:
                res, info = s.release_token(token)
                if res:
                    raise ChannelAdapterError(
                        self.env._("Error releasing token. %(value)s", value=str(info))
                    )

    def _prepare_field_type(self, field_data):
        default_values = {}
        fields = []
        for m in field_data:
            if isinstance(m, tuple):
                fields.append(m[0])
                default_values[m[0]] = m[1]
            else:
                fields.append(m)

        return fields, default_values

    def _prepare_parameters(self, values, mandatory, optional=None):
        if not optional:
            optional = []

        mandatory, mandatory_default_values = self._prepare_field_type(mandatory)
        optional, default_values = self._prepare_field_type(optional)

        default_values.update(mandatory_default_values)

        missing_fields = list(set(mandatory) - set(values))
        if missing_fields:
            raise ChannelAdapterError(
                self.env._(
                    "Missing mandatory fields %(fields)s", fields=str(missing_fields)
                )
            )

        mandatory_values = [values[x] for x in mandatory]

        optional_values = []
        found = False
        for o in optional[::-1]:
            if not found and o in values:
                found = True
            if found:
                optional_values.append(values.get(o, default_values.get(o, False)))

        return mandatory_values + optional_values[::-1]

    def _normalize_value(self, value):
        if isinstance(value, datetime.date):
            value = value.strftime(self._date_format)
        elif isinstance(value, bool):
            value = value and 1 or 0
        elif isinstance(value, int | str | list | tuple):
            pass
        else:
            raise Exception(f"Type '{type(value)}' not supported")
        return value

    def _domain_to_normalized_dict(self, domain, interval_fields=None):  # noqa: C901
        """Convert, if possible, standard Odoo domain to a dictionary.
        To do so it is necessary to convert all operators to
        equal '=' operator.
        """
        if not interval_fields:
            interval_fields = []
        else:
            if not isinstance(interval_fields, tuple | list):
                interval_fields = [interval_fields]
        res = {}
        ifields_check = {}
        for elem in domain:
            if len(elem) != 3:
                raise ValidationError(
                    self.env._(
                        "Wrong domain clause format %(domain)s", domain=str(elem)
                    )
                )
            field, op, value = elem
            if op == "=":
                if field in interval_fields:
                    for postfix in ["from", "to"]:
                        field_field = f"{field}_{postfix}"
                        ifields_check.setdefault(field, set())
                        if field_field in ifields_check[field]:
                            raise ValidationError(
                                self.env._(
                                    "Interval field %(fields)s duplicated",
                                    fields=field_field,
                                )
                            )
                        ifields_check[field].add(field_field)
                        if field_field in res:
                            raise ValidationError(
                                self.env._(
                                    "Duplicated field %(field)s", field=field_field
                                )
                            )
                        res[field_field] = self._normalize_value(value)
                else:
                    if field in res:
                        raise ValidationError(
                            self.env._("Duplicated field %(fields)s", fields=field)
                        )
                    res[field] = self._normalize_value(value)
            elif op == "!=":
                if field in interval_fields:
                    raise ValidationError(
                        self.env._(
                            "Operator %(operation)s not supported on interval "
                            "fields %(field)s",
                            operation=op,
                            field=field,
                        )
                    )
                if not isinstance(value, bool):
                    raise ValidationError(
                        self.env._(
                            "Not equal operation not supported for non boolean fields"
                        )
                    )
                if field in res:
                    raise ValidationError(
                        self.env._("Duplicated field %(name)s", name=field)
                    )
                res[field] = self._normalize_value(not value)
            elif op == "in":
                if field in interval_fields:
                    raise ValidationError(
                        self.env._(
                            "Operator %(operation)s not supported on interval "
                            "fields %(field)s",
                            operation=op,
                            field=field,
                        )
                    )
                if not isinstance(value, tuple | list):
                    raise ValidationError(
                        self.env._(
                            "Operator '%(operation)s' only supports tuples or "
                            "lists, not %(field)s",
                            operation=op,
                            field=type(value),
                        )
                    )
                if field in res:
                    raise ValidationError(self.env._("Duplicated field %s", field))
                res[field] = self._normalize_value(value)
            elif op in (">", ">=", "<", "<="):
                if field not in interval_fields:
                    raise ValidationError(
                        self.env._(
                            "The operator %s is only supported on interval fields", op
                        )
                    )
                if not isinstance(
                    value, datetime.date | datetime.datetime | int | float
                ):
                    raise ValidationError(
                        self.env._(
                            "Type %(val)s not supported for operator %(operation)s",
                            val=type(value),
                            operation=op,
                        )
                    )
                if op in (">", "<"):
                    adj = 1
                    if isinstance(value, datetime.date | datetime.datetime):
                        adj = datetime.timedelta(days=adj)
                    if op == "<":
                        op, value = "<=", value - adj
                    else:
                        op, value = ">=", value + adj
                field_field = "{}_{}".format(field, op == ">=" and "from" or "to")
                ifields_check.setdefault(field, set())
                if field_field in ifields_check[field]:
                    raise ValidationError(
                        self.env._("Interval field %s duplicated", field_field)
                    )
                ifields_check[field].add(field_field)
                if field_field in res:
                    raise ValidationError(
                        self.env._("Duplicated field %s", field_field)
                    )
                res[field_field] = self._normalize_value(value)
            else:
                raise ValidationError(self.env._("Operator %s not supported", op))
        for field in interval_fields:
            if field in ifields_check:
                if len(ifields_check[field]) != 2:
                    raise ValidationError(
                        self.env._(
                            "Interval field %s should have exactly 2 clauses "
                            "on the domain",
                            field,
                        )
                    )
        return res

    # def _check_format_domain_search_read(self, domain):
    #     values = {}
    #     for field, op, value in domain:
    #         if re.match("^(.+_)?(dfrom|dto)$", field):
    #             if op != "=":
    #                 raise NotImplementedError(
    #                     _("Operator %s not supported for field %s") % (op, field)
    #                 )
    #             if not isinstance(value, datetime.date):
    #                 raise ValidationError(
    #                     _("Date fields must be of type date, not %s") % type(value)
    #                 )
    #             value = value.strftime(self._date_format)
    #         elif field in ("rooms", "id", "reservation_code"):
    #             if op == "=":
    #                 if not isinstance(value, int):
    #                     raise ValidationError(
    #                         _("Value should be an integer for field %s "
    #                           "and operator %s")
    #                         % (field, op)
    #                     )
    #                 if field == "rooms":
    #                     value = [value]
    #             elif op == "in":
    #                 if not isinstance(value, (tuple, list)):
    #                     raise ValidationError(
    #                         _(
    #                             "Value should be a list of valued "
    #                             "for field %s and operator %s"
    #                         )
    #                         % (field, op)
    #                     )
    #             else:
    #                 raise NotImplementedError(
    #                     _("Operator %s not suported for field %s") % (op, field)
    #                 )
    #         elif field == 'mark':
    #             if op == "=":
    #                 value = value and 1 or 0
    #             elif op == '!=':
    #                 value = not value and 1 or 0
    #             else:
    #                 raise NotImplementedError(
    #                     _("Operator %s not supported for field %s") % (op, field)
    #                 )
    #         else:
    #             raise ValidationError(_("Unexpected field %s") % field)
    #         values[field] = value
    #     return values
