from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import Form, tagged
from odoo.tools import file_open

from odoo.addons.sale.tests.common import TestSaleCommon
from odoo.addons.sale_inventory_api.API import post_sale_inventory


@tagged("post_install", "-at_install")
class TestSaleInventoryApi(TestSaleCommon):
    @classmethod
    def setUpClass(cls):
        """Prepare a company connected to B&O and a serial tracked B&O product."""
        super().setUpClass()
        cls.env.user.sudo().group_ids += (
            cls.env.ref("sale_inventory_api.b_and_o_group_manager")
            + cls.env.ref("point_of_sale.group_pos_manager")
            + cls.env.ref("stock.group_stock_manager")
            + cls.env.ref("base.group_system")
        )
        cls.company = cls.env.company
        cls.company.write(
            {
                "b_and_o_api_active": True,
                "b_and_o_api_environment": "prod",
                "b_and_o_api_key": "key",
                "b_and_o_api_id": "api-id",
                "b_and_o_api_store": 42,
            }
        )
        cls.env["ir.config_parameter"].set_str("b_and_o_base_url", "https://bo.invalid")
        cls.supplier = cls.env["res.partner"].create(
            {"name": "B&O", "is_b_and_o_supplier": True}
        )
        cls.bo_product = cls.env["product.product"].create(
            {
                "name": "Speaker",
                "default_code": "1234567",
                "is_storable": True,
                "tracking": "serial",
                "invoice_policy": "order",
                "seller_ids": [Command.create({"partner_id": cls.supplier.id})],
            }
        )
        cls.warehouse = cls.env["stock.warehouse"].search(
            [("company_id", "=", cls.company.id)], limit=1
        )
        cls.lots = cls.env["stock.lot"].create(
            [
                {"name": name, "product_id": cls.bo_product.id}
                for name in ("10000001", "10000002", "10000003")
            ]
        )
        for lot in cls.lots:
            cls.env["stock.quant"]._update_available_quantity(
                cls.bo_product, cls.warehouse.lot_stock_id, 1, lot_id=lot
            )

    def _create_order(self, qty=1):
        """Return a confirmed order for the B&O product."""
        order = self.env["sale.order"].create(
            {
                "partner_id": self.partner_a.id,
                "order_line": [
                    Command.create(
                        {"product_id": self.bo_product.id, "product_uom_qty": qty}
                    )
                ],
            }
        )
        order.action_confirm()
        return order

    def _create_report(self, xmlid):
        """Return a generated report of the given type covering today."""
        today = fields.Date.today()
        report = self.env["bo.report"].create(
            {
                "date_start": today,
                "date_end": today,
                "report_type_id": self.env.ref(f"sale_inventory_api.{xmlid}").id,
            }
        )
        report.generate_data()
        return report

    def test_product_compliant_from_supplier(self):
        """A product bought from B&O is flagged, another one is not."""
        self.assertTrue(self.bo_product.is_api_b_and_o_compliant)
        self.assertFalse(self.product_a.is_api_b_and_o_compliant)

    def test_invoice_date_set_when_posting_without_date_change(self):
        """Posting an invoice that already has its date must fill the line's invoice date."""
        order = self._create_order()
        invoice = order._create_invoices()
        invoice.invoice_date = fields.Date.today()
        self.env.flush_all()
        date_before = invoice.date
        self.assertFalse(order.order_line.invoice_date)
        invoice.action_post()
        self.assertEqual(invoice.date, date_before)
        self.assertEqual(order.order_line.invoice_date, date_before)
        invoice.button_draft()
        self.assertFalse(order.order_line.invoice_date)

    def test_sale_report_sent(self):
        """Delivered serials and the remaining quantity are sent to B&O."""
        order = self._create_order(qty=3)
        move = order.picking_ids.move_ids
        move.move_line_ids[2:].unlink()
        move.picked = True
        order.picking_ids.with_context(
            skip_backorder=True, picking_ids_not_to_backorder=order.picking_ids.ids
        ).button_validate()
        order._create_invoices().action_post()
        report = self._create_report("bo_report_type_sale")
        lines = report.report_line_sale_ids
        self.assertEqual(sorted(lines.mapped("quantity")), [1, 1, 1])
        self.assertEqual(len(lines.lot_id), 2)
        with patch.object(post_sale_inventory.requests, "post") as post:
            post.return_value.status_code = 200
            post.return_value.json.return_value = {"uploadReferenceId": "guid"}
            report.send_data()
        self.assertEqual(report.status, "sent")
        self.assertEqual(report.upload_reference_guid, "guid")
        self.assertEqual(
            post.call_args.args[0], "https://bo.invalid/upload-data/api-id"
        )
        self.assertEqual(len(post.call_args.kwargs["json"]["data"]), 3)

    def test_send_failure_is_stored(self):
        """A network error marks the report as failed and keeps the message."""
        report = self._create_report("bo_report_type_sale")
        with patch.object(
            post_sale_inventory.requests, "post", side_effect=OSError("boom")
        ):
            report.send_data()
        self.assertEqual(report.status, "fail")
        self.assertIn("boom", report.error_msg)

    def test_inventory_report(self):
        """Reserved and sellable units are reported separately."""
        self._create_order()
        report = self._create_report("bo_report_type_inventory")
        self.assertEqual(
            sorted(report.report_line_quant_ids.mapped("inventory_status")),
            ["Reserved", "Sellable", "Sellable"],
        )
        report.check_data_validity()
        self.assertEqual(report.status, "correct")

    def test_pos_report(self):
        """Invoiced and closed POS orders are reported, paid ones without invoice are not."""
        config = self.env["pos.config"].create({"name": "B&O shop"})
        session = self.env["pos.session"].create(
            {"config_id": config.id, "user_id": self.env.uid}
        )
        invoice = self.env["account.move"].create(
            {"move_type": "out_invoice", "partner_id": self.partner_a.id}
        )
        orders = self.env["pos.order"].create(
            [
                {
                    "session_id": session.id,
                    "company_id": self.company.id,
                    "state": state,
                    "account_move": move.id,
                    "amount_tax": 0,
                    "amount_total": 10,
                    "amount_paid": 10,
                    "amount_return": 0,
                    "lines": [
                        Command.create(
                            {
                                "name": state,
                                "product_id": self.bo_product.id,
                                "qty": 1,
                                "price_unit": 10,
                                "price_subtotal": 10,
                                "price_subtotal_incl": 10,
                                "pack_lot_ids": [
                                    Command.create({"lot_name": lot.name})
                                ],
                            }
                        )
                    ],
                }
                for state, move, lot in (
                    ("paid", invoice, self.lots[0]),
                    ("done", self.env["account.move"], self.lots[1]),
                    ("paid", self.env["account.move"], self.lots[2]),
                )
            ]
        )
        report = self._create_report("bo_report_type_sale")
        self.assertEqual(report.report_line_sale_ids.pos_order_id, orders[:2])
        self.assertEqual(report.report_line_sale_ids.lot_id, self.lots[:2])

    def test_neutralize_blocks_sending(self):
        """Nothing can reach B&O from a neutralized database, even from the Send button."""
        report = self._create_report("bo_report_type_sale")
        report.check_data_validity()
        self.env.flush_all()
        with file_open("sale_inventory_api/data/neutralize.sql") as sql:
            self.env.cr.execute(sql.read())
        self.env.invalidate_all()
        self.assertFalse(self.company.b_and_o_api_active)
        self.assertEqual(self.company.b_and_o_api_environment, "test")
        self.assertFalse(self.company.b_and_o_api_key)
        with patch.object(post_sale_inventory.requests, "post") as post:
            with self.assertRaises(UserError):
                report.send_data()
        post.assert_not_called()

    def test_views_and_multi_company(self):
        """The views load for a B&O manager, who only sees the reports of their companies."""
        report = self._create_report("bo_report_type_sale")
        user = self.env["res.users"].create(
            {
                "name": "B&O manager",
                "login": "bo_manager",
                "company_id": self.company.id,
                "company_ids": [Command.set(self.company.ids)],
                "group_ids": [
                    Command.set(
                        self.env.ref("sale_inventory_api.b_and_o_group_manager").ids
                    )
                ],
            }
        )
        other = self.env["res.company"].create({"name": "Other"})
        other_report = report.copy({"company_id": other.id})
        found = self.env["bo.report"].with_user(user).search([])
        self.assertIn(report, found)
        self.assertNotIn(other_report, found)
        Form(report.with_user(user))
        for model in (
            "bo.report.type",
            "sale.order",
            "product.template",
            "res.partner",
            "stock.location",
            "stock.warehouse",
            "res.config.settings",
        ):
            self.env[model].get_views([(False, "form")])
