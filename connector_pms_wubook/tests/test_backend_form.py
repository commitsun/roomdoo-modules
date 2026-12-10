# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo.tests import Form

from .common import TestWubookConnector


class TestBackendForm(TestWubookConnector):
    """The Wubook backend is created from its generic backend ("Configure"),
    which opens this form with ``default_parent_id``. The form must keep the
    property of that generic backend."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pms_property = cls.env.ref("pms.main_pms_property")
        cls.payment_method_line = cls.env["account.payment.method.line"].search(
            [("company_id", "=", cls.pms_property.company_id.id)], limit=1
        ) or cls.env["account.payment.method.line"].search([], limit=1)
        # A payment journal restricted to the property, as in production: the
        # property check compares it with the property of the backend.
        cls.journal = cls.payment_method_line.journal_id
        cls.journal.pms_property_ids = cls.pms_property

    def _new_parent(self):
        return self.env["channel.backend"].create(
            {
                "name": "Generic backend",
                "pms_property_id": self.pms_property.id,
                "backend_type_id": self.backend_type1.parent_id.id,
            }
        )

    def _fill(self, form):
        form.property_code = "X"
        form.pricelist_external_id = 1
        form.wubook_journal_id = self.journal
        form.wubook_payment_method_line_id = self.payment_method_line

    def test_create_from_generic_backend_keeps_property(self):
        parent = self._new_parent()
        action = parent.channel_config()
        model = self.env[action["res_model"]].with_context(**action["context"])
        with Form(model) as form:
            self.assertEqual(form.pms_property_id, self.pms_property)
            self._fill(form)
        backend = form.save()
        self.assertEqual(backend.parent_id, parent)
        self.assertEqual(backend.pms_property_id, self.pms_property)
        self.assertEqual(parent.pms_property_id, self.pms_property)

    def test_edit_existing_backend_keeps_property(self):
        backend = self._build_backend(wubook_journal_id=self.journal.id)
        with Form(backend) as form:
            form.property_code = "Y"
        self.assertEqual(backend.property_code, "Y")
        self.assertEqual(backend.pms_property_id, self.pms_property)
