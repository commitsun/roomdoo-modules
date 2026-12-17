# Copyright 2026 Roomdoo
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from datetime import date, timedelta
from unittest import mock

from odoo.exceptions import UserError
from odoo.tests.common import tagged
from odoo.tools import mute_logger

from odoo.addons.component.tests.common import TransactionComponentCase
from odoo.addons.queue_job.tests.common import trap_jobs


def _make_backend_environment(cls):
    """Shared scaffolding: company, property, room type class, room type,
    Wubook backend, and a backend type with one room type class entry.
    Sets attributes on ``cls`` so tests can use them.
    """
    cls.company = cls.env["res.company"].create({"name": "Master Sync Co"})
    cls.pricelist_default = cls.env["product.pricelist"].create(
        {"name": "Master Sync Default", "company_id": cls.company.id}
    )
    cls.pms_property = cls.env["pms.property"].create(
        {
            "name": "Master Sync Property",
            "company_id": cls.company.id,
            "default_pricelist_id": cls.pricelist_default.id,
        }
    )
    cls.room_type_class = cls.env["pms.room.type.class"].create(
        {"name": "RTC MS", "default_code": "RTCMS"}
    )
    cls.product_a = cls.env["product.product"].create(
        {"name": "RT-MS product", "type": "service", "list_price": 100.0}
    )
    cls.room_type_a = cls.env["pms.room.type"].create(
        {
            "name": "RT-MS",
            "default_code": "RTMS",
            "class_id": cls.room_type_class.id,
            "product_id": cls.product_a.id,
            "pms_property_ids": [(6, 0, [cls.pms_property.id])],
        }
    )

    backend_type = cls.env["channel.wubook.backend.type"].create(
        {
            "name": "BT-MS",
            "model_type_id": cls.env.ref(
                "connector_pms_wubook.model_channel_wubook_backend_type"
            ).id,
            "direct_channel_type_id": cls.env.ref(
                "connector_pms_wubook.main_pms_sale_channel_wubook"
            ).id,
            "room_type_class_ids": [
                (
                    0,
                    0,
                    {
                        "wubook_room_type": "1",
                        "room_type_shortname": "RTCMS",
                    },
                )
            ],
        }
    )
    payment_method_line = cls.env["account.payment.method.line"].search([], limit=1)
    cls.backend = cls.env["channel.wubook.backend"].create(
        {
            "name": "Master Sync Backend",
            "pms_property_id": cls.pms_property.id,
            "backend_type_id": backend_type.parent_id.id,
            "username": "X",
            "password": "X",
            "property_code": "X",
            "pkey": "X",
            "pricelist_external_id": 1,
            "wubook_payment_method_line_id": payment_method_line.id,
        }
    )


@tagged("post_install", "-at_install")
class TestChannelConnectMixin(TransactionComponentCase):
    """Connection state computed field + action helpers."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _make_backend_environment(cls)

    def test_connection_state_disconnected_by_default(self):
        self.assertEqual(self.room_type_a.channel_connection_state, "disconnected")

    def test_connection_state_flips_to_connected_after_binding(self):
        self.env["channel.wubook.pms.room.type"].create(
            {
                "odoo_id": self.room_type_a.id,
                "backend_id": self.backend.id,
                "external_id": 999,
            }
        )
        self.room_type_a.invalidate_recordset()
        self.assertEqual(self.room_type_a.channel_connection_state, "connected")

    @mute_logger(
        "odoo.addons.connector_pms.wizards.wizard_connect",
        "odoo.addons.connector_pms.models.common.channel_connect_mixin",
    )
    def test_action_open_wizard_creates_pre_saved_wizard(self):
        action = self.room_type_a.action_open_channel_connect_wizard()
        self.assertEqual(action["res_model"], "channel.connect.wizard")
        self.assertTrue(action.get("res_id"))
        wizard = self.env["channel.connect.wizard"].browse(action["res_id"])
        self.assertEqual(wizard.res_model, "pms.room.type")
        self.assertEqual(wizard.res_id, self.room_type_a.id)
        self.assertEqual(wizard.backend_id, self.backend.parent_id)

    def test_action_view_connection_requires_binding(self):
        with self.assertRaises(UserError):
            self.room_type_a.action_view_channel_connections()

    def test_action_view_connection_opens_binding_form(self):
        binding = self.env["channel.wubook.pms.room.type"].create(
            {
                "odoo_id": self.room_type_a.id,
                "backend_id": self.backend.id,
                "external_id": 555,
            }
        )
        self.room_type_a.invalidate_recordset()
        action = self.room_type_a.action_view_channel_connections()
        self.assertEqual(action["res_model"], "channel.wubook.pms.room.type")
        self.assertEqual(action["res_id"], binding.id)


@tagged("post_install", "-at_install")
class TestChannelConnectWizard(TransactionComponentCase):
    """Wizard end-to-end: existing/manual/new modes."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _make_backend_environment(cls)

    def _open_wizard(self, record, mode="existing"):
        return self.env["channel.connect.wizard"].create(
            {
                "res_model": record._name,
                "res_id": record.id,
                # the wizard works on the generic backend, not the vendor one
                "backend_id": self.backend.parent_id.id,
                "mode": mode,
            }
        )

    def test_binding_model_resolved_from_res_model(self):
        wiz = self._open_wizard(self.room_type_a)
        self.assertEqual(wiz.binding_model, "channel.wubook.pms.room.type")

    def test_manual_mode_creates_binding(self):
        wiz = self._open_wizard(self.room_type_a, mode="manual")
        wiz.manual_external_id = "4242"
        with trap_jobs() as trap:
            wiz.action_connect()
        # No job: manual connect must not trigger an export
        trap.assert_jobs_count(0)
        binding = self.env["channel.wubook.pms.room.type"].search(
            [
                ("odoo_id", "=", self.room_type_a.id),
                ("backend_id", "=", self.backend.id),
            ]
        )
        self.assertEqual(len(binding), 1)
        self.assertEqual(binding.external_id, 4242)
        # Marked as already synced so the listener does not re-push
        self.assertTrue(binding.sync_date_export)

    def test_manual_mode_requires_external_id(self):
        wiz = self._open_wizard(self.room_type_a, mode="manual")
        with self.assertRaises(UserError):
            wiz.action_connect()

    def test_existing_mode_requires_selection(self):
        wiz = self._open_wizard(self.room_type_a, mode="existing")
        with self.assertRaises(UserError):
            wiz.action_connect()

    def test_existing_mode_creates_binding_from_candidate(self):
        wiz = self._open_wizard(self.room_type_a, mode="existing")
        candidate = self.env["channel.connect.wizard.candidate"].create(
            {
                "wizard_id": wiz.id,
                "backend_id": wiz.backend_id.id,
                "external_id": "314",
                "name": "Some WuBook room [#314]",
            }
        )
        wiz.selected_candidate_id = candidate
        wiz.action_connect()
        binding = self.env["channel.wubook.pms.room.type"].search(
            [
                ("odoo_id", "=", self.room_type_a.id),
                ("backend_id", "=", self.backend.id),
            ]
        )
        self.assertEqual(binding.external_id, 314)

    def test_double_connection_refused(self):
        # First connection
        wiz1 = self._open_wizard(self.room_type_a, mode="manual")
        wiz1.manual_external_id = "1001"
        wiz1.action_connect()
        # Second attempt
        wiz2 = self._open_wizard(self.room_type_a, mode="manual")
        wiz2.manual_external_id = "1002"
        with self.assertRaises(UserError):
            wiz2.action_connect()

    def test_load_candidates_excludes_already_bound(self):
        """A WuBook record already mapped by another Odoo record on the
        same backend must NOT appear as a candidate (and therefore not be
        selectable in the Selection dropdown).
        """
        # Pre-bind external_id=7777 to a first room type
        self.env["channel.wubook.pms.room.type"].create(
            {
                "odoo_id": self.room_type_a.id,
                "backend_id": self.backend.id,
                "external_id": 7777,
            }
        )
        # Open wizard on a DIFFERENT room type and ask for candidates
        other_product = self.env["product.product"].create(
            {"name": "Other RT product", "type": "service"}
        )
        other_rt = self.env["pms.room.type"].create(
            {
                "name": "RT-MS-2",
                "default_code": "RTMS2",
                "class_id": self.room_type_class.id,
                "product_id": other_product.id,
                "pms_property_ids": [(6, 0, [self.pms_property.id])],
            }
        )
        wiz = self._open_wizard(other_rt, mode="existing")
        external_records = [
            {"id": 7777, "name": "Already bound"},
            {"id": 8888, "name": "Free"},
        ]
        with mock.patch(
            "odoo.addons.connector_pms.wizards.wizard_connect."
            "ChannelConnectWizard._fetch_external_records",
            return_value=(external_records, ["Already bound", "Free"]),
        ):
            wiz.reload_candidates()
        external_ids = wiz.candidate_ids.mapped("external_id")
        self.assertIn("8888", external_ids)
        self.assertNotIn("7777", external_ids)

    def test_new_mode_creates_empty_binding_then_exports(self):
        wiz = self._open_wizard(self.room_type_a, mode="new")
        binding_model = self.env["channel.wubook.pms.room.type"]
        with mock.patch.object(type(binding_model), "export_record") as mocked_export:
            wiz.action_connect()
        mocked_export.assert_called_once()
        args, _kw = mocked_export.call_args
        self.assertEqual(args[0], self.backend)
        self.assertEqual(args[1], self.room_type_a)
        # The empty binding must already exist so the exporter can find it
        binding = binding_model.search(
            [
                ("odoo_id", "=", self.room_type_a.id),
                ("backend_id", "=", self.backend.id),
            ]
        )
        self.assertEqual(len(binding), 1)
        self.assertFalse(binding.external_id)


@tagged("post_install", "-at_install")
class TestMasterListeners(TransactionComponentCase):
    """Listeners post-binding for room types / pricelists / plans."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _make_backend_environment(cls)

    def test_room_type_no_binding_no_job(self):
        with trap_jobs() as trap:
            self.room_type_a.list_price = 200.0
        trap.assert_jobs_count(0)

    def test_room_type_with_binding_enqueues_export(self):
        binding = self.env["channel.wubook.pms.room.type"].create(
            {
                "odoo_id": self.room_type_a.id,
                "backend_id": self.backend.id,
                "external_id": 111,
            }
        )
        with trap_jobs() as trap:
            self.room_type_a.list_price = 200.0
        trap.assert_jobs_count(1)
        # The base listener enqueues export_record(backend, odoo_record)
        trap.assert_enqueued_job(
            binding.export_record,
            args=(self.backend, self.room_type_a),
        )

    def test_pricelist_with_binding_enqueues_export_on_metadata_change(self):
        pricelist = self.env["product.pricelist"].create(
            {"name": "Test PL listener", "company_id": self.company.id}
        )
        binding = self.env["channel.wubook.product.pricelist"].create(
            {
                "odoo_id": pricelist.id,
                "backend_id": self.backend.id,
                "external_id": 4040,
            }
        )
        with trap_jobs() as trap:
            pricelist.name = "Renamed PL"
        trap.assert_jobs_count(1)
        trap.assert_enqueued_job(
            binding.export_record,
            args=(self.backend, pricelist),
        )

    def test_plan_with_binding_enqueues_export_on_name_change(self):
        plan = self.env["pms.availability.plan"].create({"name": "Test Plan listener"})
        binding = self.env["channel.wubook.pms.availability.plan"].create(
            {
                "odoo_id": plan.id,
                "backend_id": self.backend.id,
                "external_id": 5050,
            }
        )
        with trap_jobs() as trap:
            plan.name = "Renamed Plan"
        trap.assert_jobs_count(1)
        trap.assert_enqueued_job(
            binding.export_record,
            args=(self.backend, plan),
        )

    def test_pricelist_item_write_triggers_only_item_listener(self):
        """Writing items via ``pricelist.write({"item_ids": [...]})`` must
        trigger the **item** listener (which enqueues one ``export_record``
        per pricelist binding via the regular-pricelist buffer) but NOT
        the pricelist-level listener that would emit a redundant
        ``update_plan_name``. The pricelist-level listener filters by
        relevant fields (``name``) and ignores ``item_ids`` writes.
        """
        pricelist = self.env["product.pricelist"].create(
            {"name": "Test PL no-spurious", "company_id": self.company.id}
        )
        binding = self.env["channel.wubook.product.pricelist"].create(
            {
                "odoo_id": pricelist.id,
                "backend_id": self.backend.id,
                "external_id": 6060,
            }
        )
        with trap_jobs() as trap:
            pricelist.write(
                {
                    "item_ids": [
                        (
                            0,
                            0,
                            {
                                "applied_on": "0_product_variant",
                                "compute_price": "fixed",
                                "product_id": self.product_a.id,
                                "pms_property_ids": [(6, 0, self.pms_property.ids)],
                                "fixed_price": 10.0,
                                "date_start_consumption": date.today()
                                + timedelta(days=1),
                                "date_end_consumption": date.today()
                                + timedelta(days=1),
                            },
                        )
                    ]
                }
            )
            self.env.cr.precommit.run()
        # Exactly ONE job from the item listener (regular-pricelist
        # buffer). No additional job from the pricelist-level listener.
        trap.assert_jobs_count(1)
        trap.assert_enqueued_job(
            binding.export_record,
            args=(self.backend, pricelist),
        )

    def test_room_type_irrelevant_field_write_does_not_trigger(self):
        """Writing a field that the Wubook room type mapper doesn't
        consume (e.g. ``note``) must not generate a job.
        """
        self.env["channel.wubook.pms.room.type"].create(
            {
                "odoo_id": self.room_type_a.id,
                "backend_id": self.backend.id,
                "external_id": 222,
            }
        )
        with trap_jobs() as trap:
            self.room_type_a.write({"description_sale": "Some note"})
        trap.assert_jobs_count(0)


@tagged("post_install", "-at_install")
class TestPlanRuleCoalescing(TransactionComponentCase):
    """Massive rule changes collapse to one job per plan binding."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _make_backend_environment(cls)
        cls.room_type_a_binding = cls.env["channel.wubook.pms.room.type"].create(
            {
                "odoo_id": cls.room_type_a.id,
                "backend_id": cls.backend.id,
                "external_id": 111,
            }
        )
        cls.plan = cls.env["pms.availability.plan"].create({"name": "Coalescing Plan"})
        cls.plan_binding = cls.env["channel.wubook.pms.availability.plan"].create(
            {
                "odoo_id": cls.plan.id,
                "backend_id": cls.backend.id,
                "external_id": 6060,
            }
        )

    def _create_rules(self, n):
        d0 = date.today() + timedelta(days=5)
        rule_vals = []
        for i in range(n):
            rule_vals.append(
                {
                    "availability_plan_id": self.plan.id,
                    "room_type_id": self.room_type_a.id,
                    "date_from": d0 + timedelta(days=i),
                    "date_to": d0 + timedelta(days=i),
                    "min_stay": 5,
                    "pms_property_id": self.pms_property.id,
                }
            )
        # First create them with the buffer trap closed (so we don't count
        # the creation jobs here).
        return self.env["pms.availability.plan.rule"].create(rule_vals)

    def test_massive_rule_change_one_job_per_plan_binding(self):
        rules = self._create_rules(20)
        self.env.cr.precommit.run()  # flush creation buffer

        with trap_jobs() as trap:
            for r in rules:
                r.min_stay = r.min_stay + 1
            self.env.cr.precommit.run()
        # Despite 20 rule writes, only ONE job is enqueued for the plan binding
        trap.assert_jobs_count(1)
        trap.assert_enqueued_job(
            self.plan_binding.export_record,
            args=(self.backend, self.plan),
        )

    def test_rule_without_plan_binding_no_job(self):
        bare_plan = self.env["pms.availability.plan"].create(
            {"name": "Bare Plan no binding"}
        )
        with trap_jobs() as trap:
            self.env["pms.availability.plan.rule"].create(
                {
                    "availability_plan_id": bare_plan.id,
                    "room_type_id": self.room_type_a.id,
                    "date_from": date.today() + timedelta(days=1),
                    "date_to": date.today() + timedelta(days=1),
                    "min_stay": 1,
                    "pms_property_id": self.pms_property.id,
                }
            )
            self.env.cr.precommit.run()
        trap.assert_jobs_count(0)


@tagged("post_install", "-at_install")
class TestRegularPricelistItemListener(TransactionComponentCase):
    """Item changes on a regular (non-flatten) connected pricelist must
    enqueue ONE ``export_record`` job per affected binding via
    transactional coalescence — replacing the legacy
    ``_scheduler_export_pricelist_items`` cron.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _make_backend_environment(cls)
        cls.room_type_a_binding = cls.env["channel.wubook.pms.room.type"].create(
            {
                "odoo_id": cls.room_type_a.id,
                "backend_id": cls.backend.id,
                "external_id": 111,
            }
        )
        cls.pricelist = cls.env["product.pricelist"].create(
            {
                "name": "Reg PL",
                "company_id": cls.company.id,
            }
        )
        cls.pricelist_binding = cls.env["channel.wubook.product.pricelist"].create(
            {
                "odoo_id": cls.pricelist.id,
                "backend_id": cls.backend.id,
                "external_id": 7777,
            }
        )

    def _add_items(self, n, start_offset=1):
        d0 = date.today() + timedelta(days=start_offset)
        return self.env["product.pricelist.item"].create(
            [
                {
                    "pricelist_id": self.pricelist.id,
                    "applied_on": "0_product_variant",
                    "compute_price": "fixed",
                    "product_id": self.product_a.id,
                    "pms_property_ids": [(6, 0, self.pms_property.ids)],
                    "fixed_price": 10.0 + i,
                    "date_start_consumption": d0 + timedelta(days=i),
                    "date_end_consumption": d0 + timedelta(days=i),
                }
                for i in range(n)
            ]
        )

    def test_single_item_write_enqueues_one_export_record(self):
        items = self._add_items(1)
        self.env.cr.precommit.run()  # flush creation buffer
        with trap_jobs() as trap:
            items.fixed_price = 99.0
            self.env.cr.precommit.run()
        trap.assert_jobs_count(1)
        trap.assert_enqueued_job(
            self.pricelist_binding.export_record,
            args=(self.backend, self.pricelist),
        )

    def test_massive_item_change_coalesces_to_one_job(self):
        items = self._add_items(50)
        self.env.cr.precommit.run()
        with trap_jobs() as trap:
            for i, it in enumerate(items):
                it.fixed_price = 100.0 + i
            self.env.cr.precommit.run()
        # 50 item writes → still ONE job for the pricelist binding
        trap.assert_jobs_count(1)
        trap.assert_enqueued_job(
            self.pricelist_binding.export_record,
            args=(self.backend, self.pricelist),
        )

    def test_unconnected_pricelist_does_not_enqueue(self):
        other_pl = self.env["product.pricelist"].create(
            {"name": "Unconnected PL", "company_id": self.company.id}
        )
        with trap_jobs() as trap:
            self.env["product.pricelist.item"].create(
                {
                    "pricelist_id": other_pl.id,
                    "applied_on": "0_product_variant",
                    "compute_price": "fixed",
                    "product_id": self.product_a.id,
                    "pms_property_ids": [(6, 0, self.pms_property.ids)],
                    "fixed_price": 50.0,
                    "date_start_consumption": date.today() + timedelta(days=1),
                    "date_end_consumption": date.today() + timedelta(days=1),
                }
            )
            self.env.cr.precommit.run()
        trap.assert_jobs_count(0)

    def test_binding_without_external_id_does_not_enqueue(self):
        # Empty binding (wizard's pre-create stage) must not generate jobs
        # until external_id is set.
        bare_pl = self.env["product.pricelist"].create(
            {"name": "Bare PL", "company_id": self.company.id}
        )
        self.env["channel.wubook.product.pricelist"].create(
            {
                "odoo_id": bare_pl.id,
                "backend_id": self.backend.id,
                # no external_id
            }
        )
        with trap_jobs() as trap:
            self.env["product.pricelist.item"].create(
                {
                    "pricelist_id": bare_pl.id,
                    "applied_on": "0_product_variant",
                    "compute_price": "fixed",
                    "product_id": self.product_a.id,
                    "pms_property_ids": [(6, 0, self.pms_property.ids)],
                    "fixed_price": 12.0,
                    "date_start_consumption": date.today() + timedelta(days=1),
                    "date_end_consumption": date.today() + timedelta(days=1),
                }
            )
            self.env.cr.precommit.run()
        trap.assert_jobs_count(0)


@tagged("post_install", "-at_install")
class TestExportRecordIdentityKey(TransactionComponentCase):
    """Bursts of changes that span several transactions must collapse
    to at most one PENDING ``export_record`` job per binding via
    queue_job's ``identity_key``. We verify the listener wires the key
    correctly; queue_job itself enforces the dedup at insert time.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _make_backend_environment(cls)
        cls.room_type_a_binding = cls.env["channel.wubook.pms.room.type"].create(
            {
                "odoo_id": cls.room_type_a.id,
                "backend_id": cls.backend.id,
                "external_id": 111,
            }
        )
        cls.pricelist = cls.env["product.pricelist"].create(
            {"name": "Identity PL", "company_id": cls.company.id}
        )
        cls.pricelist_binding = cls.env["channel.wubook.product.pricelist"].create(
            {
                "odoo_id": cls.pricelist.id,
                "backend_id": cls.backend.id,
                "external_id": 9001,
            }
        )
        cls.plan = cls.env["pms.availability.plan"].create({"name": "Identity Plan"})
        cls.plan_binding = cls.env["channel.wubook.pms.availability.plan"].create(
            {
                "odoo_id": cls.plan.id,
                "backend_id": cls.backend.id,
                "external_id": 9002,
            }
        )

    def test_pricelist_item_listener_sets_identity_key(self):
        item = self.env["product.pricelist.item"].create(
            {
                "pricelist_id": self.pricelist.id,
                "applied_on": "0_product_variant",
                "compute_price": "fixed",
                "product_id": self.product_a.id,
                "pms_property_ids": [(6, 0, self.pms_property.ids)],
                "fixed_price": 50.0,
                "date_start_consumption": date.today() + timedelta(days=2),
                "date_end_consumption": date.today() + timedelta(days=2),
            }
        )
        self.env.cr.precommit.run()
        with trap_jobs() as trap:
            item.fixed_price = 99.0
            self.env.cr.precommit.run()
        trap.assert_jobs_count(1)
        expected_key = (
            f"wubook_export_record:{self.pricelist_binding._name}"
            f":{self.pricelist_binding.id}"
        )
        trap.assert_enqueued_job(
            self.pricelist_binding.export_record,
            args=(self.backend, self.pricelist),
            properties={"identity_key": expected_key},
        )

    def test_plan_rule_listener_sets_identity_key(self):
        rule = self.env["pms.availability.plan.rule"].create(
            {
                "availability_plan_id": self.plan.id,
                "room_type_id": self.room_type_a.id,
                "date_from": date.today() + timedelta(days=3),
                "date_to": date.today() + timedelta(days=3),
                "min_stay": 5,
                "pms_property_id": self.pms_property.id,
            }
        )
        self.env.cr.precommit.run()
        with trap_jobs() as trap:
            rule.min_stay = 7
            self.env.cr.precommit.run()
        trap.assert_jobs_count(1)
        expected_key = (
            f"wubook_export_record:{self.plan_binding._name}:{self.plan_binding.id}"
        )
        trap.assert_enqueued_job(
            self.plan_binding.export_record,
            args=(self.backend, self.plan),
            properties={"identity_key": expected_key},
        )


@tagged("post_install", "-at_install")
class TestParentWithFlattenDescendantBothBuffers(TransactionComponentCase):
    """When an item change affects a parent pricelist that is itself
    connected as a regular daily pricelist AND has a flatten descendant,
    BOTH buffers fire: one regular export for the parent, one flatten
    export for the descendant. Single transaction → exactly 2 jobs.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _make_backend_environment(cls)
        cls.room_type_a_binding = cls.env["channel.wubook.pms.room.type"].create(
            {
                "odoo_id": cls.room_type_a.id,
                "backend_id": cls.backend.id,
                "external_id": 111,
            }
        )
        # Parent regular daily pricelist + binding
        cls.parent = cls.env["product.pricelist"].create(
            {"name": "Parent", "company_id": cls.company.id}
        )
        cls.parent_binding = cls.env["channel.wubook.product.pricelist"].create(
            {
                "odoo_id": cls.parent.id,
                "backend_id": cls.backend.id,
                "external_id": 8001,
            }
        )
        # Flatten descendant + binding
        cls.flat = cls.env["product.pricelist"].create(
            {
                "name": "Flat",
                "company_id": cls.company.id,
                "wubook_flatten_to_daily": True,
                "item_ids": [
                    (
                        0,
                        0,
                        {
                            "applied_on": "3_global",
                            "compute_price": "formula",
                            "base": "pricelist",
                            "base_pricelist_id": cls.parent.id,
                            "price_discount": -10.0,
                        },
                    )
                ],
            }
        )
        cls.flat_binding = cls.env["channel.wubook.product.pricelist"].create(
            {
                "odoo_id": cls.flat.id,
                "backend_id": cls.backend.id,
                "external_id": 8002,
            }
        )
        cls.d = date.today() + timedelta(days=3)

    def test_parent_item_change_fires_both_buffers(self):
        item = self.env["product.pricelist.item"].create(
            {
                "pricelist_id": self.parent.id,
                "applied_on": "0_product_variant",
                "compute_price": "fixed",
                "product_id": self.product_a.id,
                "pms_property_ids": [(6, 0, self.pms_property.ids)],
                "fixed_price": 50.0,
                "date_start_consumption": self.d,
                "date_end_consumption": self.d,
            }
        )
        self.env.cr.precommit.run()
        with trap_jobs() as trap:
            item.fixed_price = 75.0
            self.env.cr.precommit.run()
        # One regular export for the parent + one flatten export for the
        # descendant.
        trap.assert_jobs_count(2)
        trap.assert_enqueued_job(
            self.parent_binding.export_record,
            args=(self.backend, self.parent),
        )
        trap.assert_enqueued_job(
            self.flat_binding.export_flattened,
            kwargs={
                "date_from": self.d,
                "date_to": self.d,
                "room_type_ids": [self.room_type_a.id],
            },
        )


@tagged("post_install", "-at_install")
class TestExportDependencies(TransactionComponentCase):
    """`_export_dependencies()` walks referenced room types / parents."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _make_backend_environment(cls)

    def _make_pricelist_with_item(self):
        d0 = date.today() + timedelta(days=2)
        return self.env["product.pricelist"].create(
            {
                "name": "PL with room type item",
                "company_id": self.company.id,
                "item_ids": [
                    (
                        0,
                        0,
                        {
                            "applied_on": "0_product_variant",
                            "compute_price": "fixed",
                            "product_id": self.product_a.id,
                            "pms_property_ids": [(6, 0, self.pms_property.ids)],
                            "fixed_price": 50.0,
                            "date_start_consumption": d0,
                            "date_end_consumption": d0,
                        },
                    )
                ],
            }
        )

    def _build_pricelist_exporter(self, pricelist):
        with self.backend.work_on("channel.wubook.product.pricelist") as work:
            exporter = work.component(usage="direct.record.exporter")
        binding = self.env["channel.wubook.product.pricelist"].create(
            {
                "odoo_id": pricelist.id,
                "backend_id": self.backend.id,
            }
        )
        exporter.binding = binding
        return exporter

    def test_pricelist_exporter_walks_only_bound_room_types(self):
        """When the room type referenced by an item is already bound on
        this backend, the cascade re-exports it.
        """
        pricelist = self._make_pricelist_with_item()
        # Pre-bind the referenced room type so the cascade picks it up
        self.env["channel.wubook.pms.room.type"].create(
            {
                "odoo_id": self.room_type_a.id,
                "backend_id": self.backend.id,
                "external_id": 9999,
            }
        )
        exporter = self._build_pricelist_exporter(pricelist)
        with mock.patch.object(exporter, "_export_dependency") as mocked_dep:
            exporter._export_dependencies()
        called_models = [c.args[1] for c in mocked_dep.call_args_list]
        self.assertIn("channel.wubook.pms.room.type", called_models)

    def test_pricelist_exporter_skips_unbound_room_types(self):
        """An unconnected room type must NOT be auto-created from a
        cascade. The user is expected to connect it explicitly first.
        """
        pricelist = self._make_pricelist_with_item()
        exporter = self._build_pricelist_exporter(pricelist)
        with mock.patch.object(exporter, "_export_dependency") as mocked_dep:
            exporter._export_dependencies()
        mocked_dep.assert_not_called()

    def test_pricelist_exporter_skips_items_of_other_property(self):
        """Items restricted to a different property must NOT trigger any
        dependency export on this backend's cascade.
        """
        other_property = self.env["pms.property"].create(
            {
                "name": "Other Property",
                "company_id": self.company.id,
                "default_pricelist_id": self.pricelist_default.id,
            }
        )
        # An item can only be limited to a property its room type is sold in.
        self.room_type_a.pms_property_ids = [(4, other_property.id)]
        # Pre-bind the room type so it would be a candidate
        self.env["channel.wubook.pms.room.type"].create(
            {
                "odoo_id": self.room_type_a.id,
                "backend_id": self.backend.id,
                "external_id": 9999,
            }
        )
        d0 = date.today() + timedelta(days=2)
        pricelist = self.env["product.pricelist"].create(
            {
                "name": "PL only for other property",
                "company_id": self.company.id,
                "item_ids": [
                    (
                        0,
                        0,
                        {
                            "applied_on": "0_product_variant",
                            "compute_price": "fixed",
                            "product_id": self.product_a.id,
                            "fixed_price": 50.0,
                            "date_start_consumption": d0,
                            "date_end_consumption": d0,
                            "pms_property_ids": [(6, 0, [other_property.id])],
                        },
                    )
                ],
            }
        )
        exporter = self._build_pricelist_exporter(pricelist)
        with mock.patch.object(exporter, "_export_dependency") as mocked_dep:
            exporter._export_dependencies()
        mocked_dep.assert_not_called()


@tagged("post_install", "-at_install")
class TestWubookDateValid(TransactionComponentCase):
    """Both bounds of ``wubook_date_valid``: max 2 days back, max ~2 years
    ahead. Items outside that window must be filtered out by the mapper's
    ``skip_item``.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _make_backend_environment(cls)
        cls.pricelist = cls.env["product.pricelist"].create(
            {"name": "Date valid PL", "company_id": cls.company.id}
        )

    def _make_item(self, dt):
        return self.env["product.pricelist.item"].create(
            {
                "pricelist_id": self.pricelist.id,
                "applied_on": "0_product_variant",
                "compute_price": "fixed",
                "product_id": self.product_a.id,
                "pms_property_ids": [(6, 0, self.pms_property.ids)],
                "fixed_price": 10.0,
                "date_start_consumption": dt,
                "date_end_consumption": dt,
            }
        )

    def test_item_today_is_valid(self):
        item = self._make_item(date.today())
        self.assertTrue(item.wubook_date_valid())

    def test_item_one_day_back_is_valid(self):
        item = self._make_item(date.today() - timedelta(days=1))
        self.assertTrue(item.wubook_date_valid())

    def test_item_five_days_back_is_invalid(self):
        item = self._make_item(date.today() - timedelta(days=5))
        self.assertFalse(item.wubook_date_valid())

    def test_item_one_year_ahead_is_valid(self):
        item = self._make_item(date.today() + timedelta(days=365))
        self.assertTrue(item.wubook_date_valid())

    def test_item_two_years_ahead_is_valid(self):
        item = self._make_item(date.today() + timedelta(days=730))
        self.assertTrue(item.wubook_date_valid())

    def test_item_beyond_two_years_is_invalid(self):
        item = self._make_item(date.today() + timedelta(days=731))
        self.assertFalse(item.wubook_date_valid())


@tagged("post_install", "-at_install")
class TestFlattenWindowCap(TransactionComponentCase):
    """The flatten default window must never exceed Wubook's 2-year ceiling
    even if ``flatten_window_days`` on the backend is configured higher.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _make_backend_environment(cls)
        pricelist_a = cls.env["product.pricelist"].create(
            {"name": "FW A", "company_id": cls.company.id}
        )
        pricelist_b = cls.env["product.pricelist"].create(
            {
                "name": "FW B",
                "company_id": cls.company.id,
                "wubook_flatten_to_daily": True,
                "item_ids": [
                    (
                        0,
                        0,
                        {
                            "applied_on": "3_global",
                            "compute_price": "formula",
                            "base": "pricelist",
                            "base_pricelist_id": pricelist_a.id,
                            "price_discount": -10.0,
                        },
                    )
                ],
            }
        )
        cls.binding_b = cls.env["channel.wubook.product.pricelist"].create(
            {
                "odoo_id": pricelist_b.id,
                "backend_id": cls.backend.id,
                "external_id": 1234,
            }
        )

    def test_default_window_capped_to_two_years(self):
        # Backend configured way beyond Wubook's limit
        self.backend.flatten_window_days = 5000
        date_from, date_to = self.binding_b._get_flatten_default_window()
        self.assertEqual(date_from, date.today())
        self.assertEqual(date_to, date.today() + timedelta(days=730))

    def test_default_window_under_cap_left_alone(self):
        self.backend.flatten_window_days = 100
        date_from, date_to = self.binding_b._get_flatten_default_window()
        self.assertEqual(date_to - date_from, timedelta(days=99))


@tagged("post_install", "-at_install")
class TestRoomTypeConnectTriggersDependents(TransactionComponentCase):
    """Connecting a room type AFTER pricelists / plans were already
    connected must re-enqueue an export for every dependent binding so
    items / rules previously skipped (because the room type wasn't
    bound) can now be pushed.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _make_backend_environment(cls)
        # Pricelist + plan already connected on this backend
        cls.pricelist = cls.env["product.pricelist"].create(
            {
                "name": "Dep PL",
                "company_id": cls.company.id,
                "item_ids": [
                    (
                        0,
                        0,
                        {
                            "applied_on": "0_product_variant",
                            "compute_price": "fixed",
                            "product_id": cls.product_a.id,
                            "pms_property_ids": [(6, 0, cls.pms_property.ids)],
                            "fixed_price": 50.0,
                            "date_start_consumption": date.today() + timedelta(days=2),
                            "date_end_consumption": date.today() + timedelta(days=2),
                        },
                    )
                ],
            }
        )
        cls.pricelist_binding = cls.env["channel.wubook.product.pricelist"].create(
            {
                "odoo_id": cls.pricelist.id,
                "backend_id": cls.backend.id,
                "external_id": 7001,
            }
        )
        cls.plan = cls.env["pms.availability.plan"].create({"name": "Dep plan"})
        cls.env["pms.availability.plan.rule"].create(
            {
                "availability_plan_id": cls.plan.id,
                "room_type_id": cls.room_type_a.id,
                "date_from": date.today() + timedelta(days=2),
                "date_to": date.today() + timedelta(days=2),
                "pms_property_id": cls.pms_property.id,
            }
        )
        cls.plan_binding = cls.env["channel.wubook.pms.availability.plan"].create(
            {
                "odoo_id": cls.plan.id,
                "backend_id": cls.backend.id,
                "external_id": 7002,
            }
        )

    def test_manual_connect_triggers_dependent_reexports(self):
        wiz = self.env["channel.connect.wizard"].create(
            {
                "res_model": "pms.room.type",
                "res_id": self.room_type_a.id,
                "backend_id": self.backend.parent_id.id,
                "mode": "manual",
                "manual_external_id": "5050",
            }
        )
        with trap_jobs() as trap:
            wiz.action_connect()
            self.env.cr.precommit.run()
        # One job per dependent binding (1 pricelist + 1 plan = 2)
        trap.assert_jobs_count(2)
        trap.assert_enqueued_job(
            self.pricelist_binding.export_record,
            args=(self.backend, self.pricelist),
        )
        trap.assert_enqueued_job(
            self.plan_binding.export_record,
            args=(self.backend, self.plan),
        )

    def test_no_trigger_when_no_dependent_references(self):
        # Other room type with no pricelist/plan referencing it
        other_product = self.env["product.product"].create(
            {"name": "Other dep product", "type": "service"}
        )
        other_rt = self.env["pms.room.type"].create(
            {
                "name": "RT-orphan",
                "default_code": "ORP",
                "class_id": self.room_type_class.id,
                "product_id": other_product.id,
                "pms_property_ids": [(6, 0, [self.pms_property.id])],
            }
        )
        wiz = self.env["channel.connect.wizard"].create(
            {
                "res_model": "pms.room.type",
                "res_id": other_rt.id,
                "backend_id": self.backend.parent_id.id,
                "mode": "manual",
                "manual_external_id": "5051",
            }
        )
        with trap_jobs() as trap:
            wiz.action_connect()
            self.env.cr.precommit.run()
        trap.assert_jobs_count(0)


@tagged("post_install", "-at_install")
class TestHotfixNameUpdates(TransactionComponentCase):
    """The two ``update_*_name`` XMLRPC calls were commented out behind a
    HOTFIX. Phase 3 reactivates them; here we assert the adapter wires the
    call to the right endpoint name. Real XMLRPC traffic is mocked.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _make_backend_environment(cls)

    def _build_adapter(self, binding_model):
        with self.backend.work_on(binding_model) as work:
            return work.component(usage="backend.adapter")

    def test_pricelist_adapter_calls_update_plan_name(self):
        adapter = self._build_adapter("channel.wubook.product.pricelist")
        with mock.patch.object(adapter, "_exec") as mocked_exec:
            adapter.write(
                42,
                {"type": "standard", "name": "Renamed PL", "daily": 1},
            )
        called_endpoints = [c.args[0] for c in mocked_exec.call_args_list]
        self.assertIn("update_plan_name", called_endpoints)

    def test_plan_adapter_calls_rplan_rename(self):
        adapter = self._build_adapter("channel.wubook.pms.availability.plan")
        with mock.patch.object(adapter, "_exec") as mocked_exec:
            adapter.write(42, {"name": "Renamed plan"})
        called_endpoints = [c.args[0] for c in mocked_exec.call_args_list]
        self.assertIn("rplan_rename_rplan", called_endpoints)


@tagged("post_install", "-at_install")
class TestNameNotResentWhenUnchanged(TransactionComponentCase):
    """The pricelist / plan mappers must skip ``name`` when the value
    matches ``wubook_last_synced_name`` so the scheduler-driven re-export
    triggered by item / rule changes doesn't fire a redundant
    ``update_plan_name`` / ``rplan_rename_rplan`` XMLRPC call.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _make_backend_environment(cls)

    def test_pricelist_mapper_skips_name_when_unchanged(self):
        pricelist = self.env["product.pricelist"].create(
            {"name": "Stable PL", "company_id": self.company.id}
        )
        binding = self.env["channel.wubook.product.pricelist"].create(
            {
                "odoo_id": pricelist.id,
                "backend_id": self.backend.id,
                "external_id": 8001,
                "wubook_last_synced_name": "Stable PL",
            }
        )
        with self.backend.work_on("channel.wubook.product.pricelist") as work:
            mapper = work.component(usage="export.mapper")
        result = mapper.name(binding)
        self.assertIsNone(result)

    def test_pricelist_mapper_emits_name_when_changed(self):
        pricelist = self.env["product.pricelist"].create(
            {"name": "Renamed PL", "company_id": self.company.id}
        )
        binding = self.env["channel.wubook.product.pricelist"].create(
            {
                "odoo_id": pricelist.id,
                "backend_id": self.backend.id,
                "external_id": 8002,
                "wubook_last_synced_name": "Old PL name",
            }
        )
        with self.backend.work_on("channel.wubook.product.pricelist") as work:
            mapper = work.component(usage="export.mapper")
        result = mapper.name(binding)
        self.assertEqual(result, {"name": "Renamed PL"})

    def test_pricelist_mapper_emits_name_when_never_synced(self):
        pricelist = self.env["product.pricelist"].create(
            {"name": "Brand new PL", "company_id": self.company.id}
        )
        binding = self.env["channel.wubook.product.pricelist"].create(
            {
                "odoo_id": pricelist.id,
                "backend_id": self.backend.id,
            }
        )
        with self.backend.work_on("channel.wubook.product.pricelist") as work:
            mapper = work.component(usage="export.mapper")
        result = mapper.name(binding)
        self.assertEqual(result, {"name": "Brand new PL"})

    def test_plan_mapper_skips_name_when_unchanged(self):
        plan = self.env["pms.availability.plan"].create({"name": "Stable Plan"})
        binding = self.env["channel.wubook.pms.availability.plan"].create(
            {
                "odoo_id": plan.id,
                "backend_id": self.backend.id,
                "external_id": 9001,
                "wubook_last_synced_name": "Stable Plan",
            }
        )
        with self.backend.work_on("channel.wubook.pms.availability.plan") as work:
            mapper = work.component(usage="export.mapper")
        result = mapper.name(binding)
        self.assertIsNone(result)

    def test_plan_mapper_emits_name_when_changed(self):
        plan = self.env["pms.availability.plan"].create({"name": "Renamed Plan"})
        binding = self.env["channel.wubook.pms.availability.plan"].create(
            {
                "odoo_id": plan.id,
                "backend_id": self.backend.id,
                "external_id": 9002,
                "wubook_last_synced_name": "Original Plan",
            }
        )
        with self.backend.work_on("channel.wubook.pms.availability.plan") as work:
            mapper = work.component(usage="export.mapper")
        result = mapper.name(binding)
        self.assertEqual(result, {"name": "Renamed Plan"})


@tagged("post_install", "-at_install")
class TestAvailabilityListener(TransactionComponentCase):
    """Property availability exports to Wubook. Two trigger paths:

    * A night that nothing had touched starts being occupied, so a
      ``pms.availability`` row appears and its listener fires on create.
    * The declared inventory moves on a ``pms.inventory.rule``, which is
      what caps the value shipped to Wubook, ``min(real_avail,
      inventory)``. ``real_avail`` is intentionally NOT a
      trigger because the cap can absorb the change (no-op).

    Both paths share the same precommit buffer so simultaneous events
    collapse to one ``export_record`` job per ``(backend × property)``
    pair, with ``identity_key`` for cross-transaction dedup.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _make_backend_environment(cls)
        cls.room_type_a_binding = cls.env["channel.wubook.pms.room.type"].create(
            {
                "odoo_id": cls.room_type_a.id,
                "backend_id": cls.backend.id,
                "external_id": 111,
            }
        )
        cls.property_avail_binding = cls.env[
            "channel.wubook.pms.property.availability"
        ].create(
            {
                "odoo_id": cls.pms_property.id,
                "backend_id": cls.backend.id,
                "external_id": cls.pms_property.id,
            }
        )
        cls.plan = cls.env["pms.availability.plan"].create(
            {"name": "Avail Listener Plan"}
        )
        cls.plan_binding = cls.env["channel.wubook.pms.availability.plan"].create(
            {
                "odoo_id": cls.plan.id,
                "backend_id": cls.backend.id,
                "external_id": 7070,
            }
        )
        cls.d0 = date.today() + timedelta(days=4)

    def _make_avail(self):
        return self.env["pms.availability"].create(
            {
                "room_type_id": self.room_type_a.id,
                "pms_property_id": self.pms_property.id,
                "date": self.d0,
            }
        )

    def _make_rule(self, day_offset=0, **overrides):
        vals = {
            "availability_plan_id": self.plan.id,
            "room_type_id": self.room_type_a.id,
            "pms_property_id": self.pms_property.id,
            "date_from": self.d0 + timedelta(days=day_offset),
            "date_to": self.d0 + timedelta(days=day_offset),
            "min_stay": 5,
        }
        vals.update(overrides)
        return self.env["pms.availability.plan.rule"].create(vals)

    def _make_inventory_rule(self, day_offset=0, **overrides):
        day = self.d0 + timedelta(days=day_offset)
        vals = {
            "room_type_id": self.room_type_a.id,
            "pms_property_id": self.pms_property.id,
            "date_from": day,
            "date_to": day,
            "max_avail": 5,
        }
        vals.update(overrides)
        return self.env["pms.inventory.rule"].create(vals)

    def test_create_enqueues_property_export(self):
        with trap_jobs() as trap:
            self._make_avail()
            self.env.cr.precommit.run()
        trap.assert_jobs_count(1)
        trap.assert_enqueued_job(
            self.property_avail_binding.export_record,
            args=(self.backend, self.pms_property),
            properties={
                "identity_key": (
                    f"wubook_export_property_avail:{self.backend.id}"
                    f":{self.pms_property.id}"
                )
            },
        )

    def test_write_inventory_enqueues_property_export(self):
        # The declared inventory is the trigger, not ``real_avail``: it is
        # what caps the value actually pushed to Wubook. The listener lives
        # on ``pms.inventory.rule`` and shares the property-avail precommit
        # buffer, so this results in one property export per
        # (backend × property).
        rule = self._make_inventory_rule()
        self.env.cr.precommit.run()  # flush the buffer from the rule create
        with trap_jobs() as trap:
            rule.write({"max_avail": 2})
            self.env.cr.precommit.run()
        trap.assert_jobs_count(1)
        trap.assert_enqueued_job(
            self.property_avail_binding.export_record,
            args=(self.backend, self.pms_property),
            properties={
                "identity_key": (
                    f"wubook_export_property_avail:{self.backend.id}"
                    f":{self.pms_property.id}"
                )
            },
        )

    def test_without_property_binding_no_enqueue(self):
        # Unbind the property
        self.property_avail_binding.unlink()
        with trap_jobs() as trap:
            self._make_avail()
            self.env.cr.precommit.run()
        trap.assert_jobs_count(0)

    def test_room_type_not_bound_no_enqueue(self):
        # Property is bound but a room type without backend binding
        # must not trigger anything.
        other_product = self.env["product.product"].create(
            {"name": "Other prod", "type": "service"}
        )
        other_rt = self.env["pms.room.type"].create(
            {
                "name": "RT-other",
                "default_code": "RTOT",
                "class_id": self.room_type_class.id,
                "product_id": other_product.id,
                "pms_property_ids": [(6, 0, [self.pms_property.id])],
            }
        )
        with trap_jobs() as trap:
            self.env["pms.availability"].create(
                {
                    "room_type_id": other_rt.id,
                    "pms_property_id": self.pms_property.id,
                    "date": self.d0,
                }
            )
            self.env.cr.precommit.run()
        trap.assert_jobs_count(0)

    def test_massive_inventory_writes_collapse_to_one_job(self):
        # Five inventory rules on different dates all moving → still ONE
        # property-export job per (backend × property).
        rules = self.env["pms.inventory.rule"]
        for i in range(5):
            rules |= self._make_inventory_rule(day_offset=i)
        self.env.cr.precommit.run()  # flush the buffer from the rule creates
        with trap_jobs() as trap:
            for r in rules:
                r.write({"max_avail": 1})
            self.env.cr.precommit.run()
        trap.assert_jobs_count(1)

    def test_closing_inventory_does_not_reexport_the_plan(self):
        # Closing the inventory of a night is the front calendar
        # sale-availability edit. It must enqueue the property export and
        # NOTHING else: the inventory left the plan rules, so the
        # restrictions payload of the plan has not changed.
        rule = self._make_inventory_rule()
        self.env.cr.precommit.run()  # flush the buffer from the rule create
        with trap_jobs() as trap:
            rule.write({"max_avail": 0})
            self.env.cr.precommit.run()
        trap.assert_jobs_count(1)
        trap.assert_enqueued_job(
            self.property_avail_binding.export_record,
            args=(self.backend, self.pms_property),
            properties={
                "identity_key": (
                    f"wubook_export_property_avail:{self.backend.id}"
                    f":{self.pms_property.id}"
                )
            },
        )

    def test_inventory_create_on_existing_avail_enqueues_property_export(self):
        # Capping a date whose ``pms.availability`` record already exists
        # creates no availability record, so the inventory rule create
        # itself must stage the property export.
        self._make_avail()
        self.env.cr.precommit.run()  # flush avail-create buffer
        with trap_jobs() as trap:
            self._make_inventory_rule(max_avail=0)
            self.env.cr.precommit.run()
        trap.assert_jobs_count(1)
        trap.assert_enqueued_job(
            self.property_avail_binding.export_record,
            args=(self.backend, self.pms_property),
        )

    def test_inventory_unlink_enqueues_property_export(self):
        # Deleting an inventory rule lifts its cap → the bookable count
        # changes → property export.
        rule = self._make_inventory_rule()
        self.env.cr.precommit.run()
        with trap_jobs() as trap:
            rule.unlink()
            self.env.cr.precommit.run()
        trap.assert_jobs_count(1)
        trap.assert_enqueued_job(
            self.property_avail_binding.export_record,
            args=(self.backend, self.pms_property),
        )


@tagged("post_install", "-at_install")
class TestFolioImportAvailabilityExport(TransactionComponentCase):
    """A folio arriving from Wubook must re-publish the availability it moved.

    The importer creates every record under ``connector_no_export=True``,
    which is exactly the flag the avail / line / reservation listeners check
    before staging a push. So nothing downstream of an import ever schedules
    the property export: the importer has to do it itself, otherwise the
    channel keeps selling a room the PMS has already given away.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _make_backend_environment(cls)
        cls.room_type_a_binding = cls.env["channel.wubook.pms.room.type"].create(
            {
                "odoo_id": cls.room_type_a.id,
                "backend_id": cls.backend.id,
                "external_id": 111,
            }
        )
        cls.property_avail_binding = cls.env[
            "channel.wubook.pms.property.availability"
        ].create(
            {
                "odoo_id": cls.pms_property.id,
                "backend_id": cls.backend.id,
                "external_id": cls.pms_property.id,
            }
        )
        cls.availability_plan = cls.env["pms.availability.plan"].create(
            {"name": "Folio Import Plan"}
        )
        cls.pricelist_default.write(
            {
                "availability_plan_id": cls.availability_plan.id,
                "is_pms_available": True,
            }
        )
        cls.room = cls.env["pms.room"].create(
            {
                "name": "Room MS 1",
                "room_type_id": cls.room_type_a.id,
                "pms_property_id": cls.pms_property.id,
                "capacity": 2,
            }
        )
        cls.sale_channel = cls.env["pms.sale.channel"].create(
            {"name": "Wubook OTA", "channel_type": "indirect"}
        )
        cls.checkin = date.today() + timedelta(days=10)
        cls.checkout = cls.checkin + timedelta(days=2)

    def _import_reservation(self, checkin=None):
        """Create a reservation the way an import leaves it: under
        ``connector_no_export=True``, so no listener stages anything.
        """
        checkin = checkin or self.checkin
        return (
            self.env["pms.reservation"]
            .with_context(connector_no_export=True)
            .create(
                {
                    "pms_property_id": self.pms_property.id,
                    "checkin": checkin,
                    "checkout": checkin + timedelta(days=2),
                    "partner_name": "Imported guest",
                    "sale_channel_origin_id": self.sale_channel.id,
                    "room_type_id": self.room_type_a.id,
                }
            )
        )

    def _folio_binding(self, folio, external_id=987654):
        return self.env["channel.wubook.pms.folio"].create(
            {
                "odoo_id": folio.id,
                "backend_id": self.backend.id,
                "external_id": external_id,
            }
        )

    def _importer(self):
        with self.backend.work_on("channel.wubook.pms.folio") as work:
            return work.component_by_name("channel.wubook.pms.folio.importer")

    def test_import_flag_silences_the_reservation_listener(self):
        """The cause of the bug, pinned: the importer works under
        ``connector_no_export=True`` and while that flag is on the listeners
        stage nothing, so publishing availability is the importer's job.

        The write is made here explicitly instead of being left to the
        create: ``pms.reservation.splitted`` is a stored compute that
        assigns ``preferred_room_id`` as a side effect, and a deferred
        recompute runs in whichever environment flushes first
        (``Transaction.flush()`` takes one out of a ``WeakSet``, i.e. by
        memory address) while the guard only reads ``record.env.context``.
        Asserting on the create was therefore a coin toss -- the flag was
        simply not in the environment the guard looked at. What the guard
        does promise is what is pinned here.
        """
        reservation = self._import_reservation()
        # Settle every deferred recompute the create left pending and drain
        # whatever they staged, so the only thing the trap below can see is
        # the write this test makes.
        self.env.cr.flush()
        with trap_jobs() as trap:
            reservation.with_context(connector_no_export=True).write(
                {"preferred_room_id": self.room.id}
            )
            self.env.cr.precommit.run()
        trap.assert_jobs_count(0)

    def test_importer_stages_property_export(self):
        folio = self._import_reservation().folio_id
        binding = self._folio_binding(folio)
        self.env.cr.precommit.run()
        with trap_jobs() as trap:
            self._importer()._refresh_availability_export(binding)
            self.env.cr.precommit.run()
        trap.assert_jobs_count(1)
        trap.assert_enqueued_job(
            self.property_avail_binding.export_record,
            args=(self.backend, self.pms_property),
            properties={
                "identity_key": (
                    f"wubook_export_property_avail:{self.backend.id}"
                    f":{self.pms_property.id}"
                )
            },
        )

    def test_the_generic_hook_stages_the_property_export(self):
        """Another channel manager imports under the same flag and publishes
        through the generic hook, so Wubook hears of its bookings too."""
        reservation = self._import_reservation()
        self.env.cr.precommit.run()
        with trap_jobs() as trap:
            reservation._connector_publish_availability()
            self.env.cr.precommit.run()
        trap.assert_jobs_count(1)
        trap.assert_enqueued_job(
            self.property_avail_binding.export_record,
            args=(self.backend, self.pms_property),
            properties={
                "identity_key": (
                    f"wubook_export_property_avail:{self.backend.id}"
                    f":{self.pms_property.id}"
                )
            },
        )
        self.assertEqual(
            (
                self.property_avail_binding.wubook_pending_date_from,
                self.property_avail_binding.wubook_pending_date_to,
            ),
            (self.checkin, self.checkout - timedelta(days=1)),
        )

    def test_several_imports_collapse_to_one_job(self):
        bindings = [
            self._folio_binding(
                self._import_reservation(
                    checkin=self.checkin + timedelta(days=3 * offset)
                ).folio_id,
                external_id=500 + offset,
            )
            for offset in range(3)
        ]
        self.env.cr.precommit.run()
        with trap_jobs() as trap:
            importer = self._importer()
            for binding in bindings:
                importer._refresh_availability_export(binding)
            self.env.cr.precommit.run()
        trap.assert_jobs_count(1)

    def test_folio_without_reservations_stages_nothing(self):
        folio = self.env["pms.folio"].create(
            {
                "pms_property_id": self.pms_property.id,
                "partner_name": "Empty folio",
                "sale_channel_origin_id": self.sale_channel.id,
            }
        )
        binding = self._folio_binding(folio, external_id=123456)
        self.env.cr.precommit.run()
        with trap_jobs() as trap:
            self._importer()._refresh_availability_export(binding)
            self.env.cr.precommit.run()
        trap.assert_jobs_count(0)

    def test_unbound_room_type_stages_nothing(self):
        """The backend only sells what it has mapped: a folio on an
        unbound room type has nothing to publish."""
        folio = self._import_reservation().folio_id
        binding = self._folio_binding(folio)
        self.room_type_a_binding.unlink()
        self.env.cr.precommit.run()
        with trap_jobs() as trap:
            self._importer()._refresh_availability_export(binding)
            self.env.cr.precommit.run()
        trap.assert_jobs_count(0)

    def test_property_not_connected_stages_nothing(self):
        folio = self._import_reservation().folio_id
        binding = self._folio_binding(folio)
        self.property_avail_binding.unlink()
        self.env.cr.precommit.run()
        with trap_jobs() as trap:
            self._importer()._refresh_availability_export(binding)
            self.env.cr.precommit.run()
        trap.assert_jobs_count(0)


@tagged("post_install", "-at_install")
class TestRoomReassignmentAvailabilityExport(TransactionComponentCase):
    """Moving a reservation between rooms must publish BOTH sides.

    Two things conspire against it. Reassigning from the reservation header
    only recomputes ``line.room_id`` through ``_write()``, which
    ``component_event`` never sees; and the event that does fire carries the
    room the reservation moved INTO, never the one it left — so gating the
    push on the room types we can see drops the freed side whenever the
    destination room type is not sold on the backend.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _make_backend_environment(cls)
        cls.room_type_a_binding = cls.env["channel.wubook.pms.room.type"].create(
            {
                "odoo_id": cls.room_type_a.id,
                "backend_id": cls.backend.id,
                "external_id": 222,
            }
        )
        cls.property_avail_binding = cls.env[
            "channel.wubook.pms.property.availability"
        ].create(
            {
                "odoo_id": cls.pms_property.id,
                "backend_id": cls.backend.id,
                "external_id": cls.pms_property.id,
            }
        )
        cls.plan = cls.env["pms.availability.plan"].create({"name": "Reassign Plan"})
        cls.pricelist_default.write(
            {"availability_plan_id": cls.plan.id, "is_pms_available": True}
        )
        cls.room_a1, cls.room_a2 = (
            cls.env["pms.room"].create(
                {
                    "name": name,
                    "room_type_id": cls.room_type_a.id,
                    "pms_property_id": cls.pms_property.id,
                    "capacity": 2,
                }
            )
            for name in ("Reassign A1", "Reassign A2")
        )
        # A room type the backend does not sell (internal room, offline type).
        unsold_product = cls.env["product.product"].create(
            {"name": "RT-unsold product", "type": "service", "list_price": 80.0}
        )
        cls.room_type_unsold = cls.env["pms.room.type"].create(
            {
                "name": "RT-unsold",
                "default_code": "RTUN",
                "class_id": cls.room_type_class.id,
                "product_id": unsold_product.id,
                "pms_property_ids": [(6, 0, [cls.pms_property.id])],
            }
        )
        cls.room_unsold = cls.env["pms.room"].create(
            {
                "name": "Reassign internal",
                "room_type_id": cls.room_type_unsold.id,
                "pms_property_id": cls.pms_property.id,
                "capacity": 2,
            }
        )
        cls.sale_channel = cls.env["pms.sale.channel"].create(
            {"name": "Reassign channel", "channel_type": "indirect"}
        )

    def _reservation(self, nights=2):
        reservation = self.env["pms.reservation"].create(
            {
                "pms_property_id": self.pms_property.id,
                "checkin": date.today() + timedelta(days=20),
                "checkout": date.today() + timedelta(days=20 + nights),
                "partner_name": "Reassign guest",
                "sale_channel_origin_id": self.sale_channel.id,
                "room_type_id": self.room_type_a.id,
                "preferred_room_id": self.room_a1.id,
            }
        )
        self.env.cr.precommit.run()  # flush the buffer filled by the create
        return reservation

    def _assert_property_export(self, trap):
        trap.assert_jobs_count(1)
        trap.assert_enqueued_job(
            self.property_avail_binding.export_record,
            args=(self.backend, self.pms_property),
            properties={
                "identity_key": (
                    f"wubook_export_property_avail:{self.backend.id}"
                    f":{self.pms_property.id}"
                )
            },
        )

    def test_header_reassignment_stages_export(self):
        reservation = self._reservation()
        with trap_jobs() as trap:
            reservation.preferred_room_id = self.room_a2.id
            self.env.cr.precommit.run()
        self._assert_property_export(trap)

    def test_header_reassignment_to_unsold_type_stages_export(self):
        """The guest moves into a room the backend does not sell: the room
        left behind is back on sale and has to be published."""
        reservation = self._reservation()
        with trap_jobs() as trap:
            reservation.preferred_room_id = self.room_unsold.id
            self.env.cr.precommit.run()
        self._assert_property_export(trap)

    def test_line_room_write_to_unsold_type_stages_export(self):
        reservation = self._reservation()
        with trap_jobs() as trap:
            reservation.reservation_line_ids.write({"room_id": self.room_unsold.id})
            self.env.cr.precommit.run()
        self._assert_property_export(trap)

    def test_state_change_is_still_scoped_to_bound_room_types(self):
        """Cancelling does not move rooms, so the room types on the lines are
        the whole footprint and the scope check still applies."""
        reservation = self._reservation()
        reservation.preferred_room_id = self.room_unsold.id
        self.env.cr.precommit.run()
        self.room_type_a_binding.unlink()
        with trap_jobs() as trap:
            reservation.action_cancel()
            self.env.cr.precommit.run()
        trap.assert_jobs_count(0)

    def test_reassignment_without_connected_property_stages_nothing(self):
        reservation = self._reservation()
        self.property_avail_binding.unlink()
        with trap_jobs() as trap:
            reservation.preferred_room_id = self.room_a2.id
            self.env.cr.precommit.run()
        trap.assert_jobs_count(0)

    def _clear_pending_window(self):
        self.property_avail_binding.with_context(connector_no_export=True).write(
            {"wubook_pending_date_from": False, "wubook_pending_date_to": False}
        )

    def _pending_window(self):
        binding = self.property_avail_binding
        binding.invalidate_recordset(
            ["wubook_pending_date_from", "wubook_pending_date_to"]
        )
        return binding.wubook_pending_date_from, binding.wubook_pending_date_to

    def _stay(self, reservation):
        return reservation.checkin, reservation.checkout - timedelta(days=1)

    def test_header_reassignment_stages_only_the_stay(self):
        """A reassignment moves rooms, not nights: the export covers the stay,
        not the two years of calendar Wubook holds."""
        reservation = self._reservation()
        self._clear_pending_window()
        with trap_jobs():
            reservation.preferred_room_id = self.room_a2.id
            self.env.cr.precommit.run()
        self.assertEqual(self._pending_window(), self._stay(reservation))

    def test_same_room_rewrite_stages_only_the_stay(self):
        """The apps send the room the reservation already had: still no reason
        to publish the whole calendar."""
        reservation = self._reservation()
        self._clear_pending_window()
        with trap_jobs():
            reservation.write({"preferred_room_id": reservation.preferred_room_id.id})
            self.env.cr.precommit.run()
        self.assertEqual(self._pending_window(), self._stay(reservation))

    def test_header_reassignment_to_unsold_type_stages_only_the_stay(self):
        reservation = self._reservation()
        self._clear_pending_window()
        with trap_jobs():
            reservation.preferred_room_id = self.room_unsold.id
            self.env.cr.precommit.run()
        self.assertEqual(self._pending_window(), self._stay(reservation))

    def test_line_room_write_stages_only_its_nights(self):
        reservation = self._reservation()
        self._clear_pending_window()
        with trap_jobs():
            reservation.reservation_line_ids.write({"room_id": self.room_a2.id})
            self.env.cr.precommit.run()
        self.assertEqual(self._pending_window(), self._stay(reservation))

    def test_line_date_write_stages_the_night_left_and_the_night_taken(self):
        """The write event only knows the night the line moved to: the one it
        freed is staged by the line's ``write`` before the move."""
        reservation = self._reservation(nights=1)
        line = reservation.reservation_line_ids
        night_left = line.date
        night_taken = night_left + timedelta(days=5)
        self._clear_pending_window()
        with trap_jobs():
            line.write({"date": night_taken})
            self.env.cr.precommit.run()
        self.assertEqual(self._pending_window(), (night_left, night_taken))
