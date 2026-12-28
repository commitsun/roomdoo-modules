from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestDocumentTypes(TransactionCase):
    def test_klippa_reads_spanish_identity_documents(self):
        pms_property = self.env["pms.property"]
        spain = self.env.ref("base.es").id

        self.assertEqual(
            pms_property._get_document_type("I", "D", spain),
            self.env.ref("pms_partner_identification.document_type_national_id"),
        )
        self.assertEqual(
            pms_property._get_document_type("I", "R", spain),
            self.env.ref("pms_l10n_es.document_type_spanish_residence"),
        )
