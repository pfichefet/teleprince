from odoo import api, fields, models


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    invoice_date = fields.Date(
        string="Invoice Date", compute="_compute_invoice_date", store=True
    )

    @api.depends(
        "invoice_lines",
        "invoice_lines.date",
        "invoice_lines.parent_state",
        "pos_order_line_ids",
        "pos_order_line_ids.order_id.date_order",
        "pos_order_line_ids.order_id.state",
    )
    def _compute_invoice_date(self):
        """
        Take the earliest accounting date of the posted invoices, or else of the paid POS orders.
        The state of the invoice is a dependency on its own: posting an invoice does not always
        change its date, and the line would otherwise never get an invoice date.
        """
        for line in self:
            list_invoice_date = line.invoice_lines.filtered(
                lambda inv_line: inv_line.parent_state == "posted"
            ).mapped("date")
            list_pos_order_date = line.pos_order_line_ids.order_id.filtered(
                lambda pos_order: pos_order.state in ["paid", "done"]
            ).mapped("date_order")
            if list_invoice_date:
                line.invoice_date = min(list_invoice_date)
            elif list_pos_order_date:
                line.invoice_date = min(list_pos_order_date)
            else:
                line.invoice_date = False

    def prepare_bo_report_line(self, report):
        """
        Prepare one report line per stock move line, with its serial number, and one more line for
        the ordered quantity that is not delivered yet.

        :param report: ``bo.report`` that will hold the lines
        :return: list of values to create ``bo.report.line.sale`` records
        """
        self.ensure_one()
        sn_values = []
        base_values = {
            "sale_line_id": self.id,
            "report_id": report.id,
            "warehouse_id": self.warehouse_id.id,
            "date": self.invoice_date,
            "product_id": self.product_id.id,
            "company_id": self.company_id.id,
        }
        move_quantity = 0.0
        for stock_move in self.move_ids:
            for sml in stock_move.move_line_ids:
                qty_done = sml.quantity if sml.picked else 0.0
                values = base_values.copy()
                values.update(
                    {
                        "quantity": qty_done,
                        "lot_id": sml.lot_id.id,
                        "uom_id": sml.uom_id.id,
                    }
                )
                move_quantity += sml.uom_id._compute_quantity(
                    qty_done, self.product_uom_id
                )
                sn_values.append(values)
        quantity_left = self.product_uom_qty - move_quantity
        if not self.product_uom_id.is_zero(quantity_left):
            values = base_values.copy()
            values.update(
                {
                    "quantity": quantity_left,
                    "uom_id": self.product_uom_id.id,
                }
            )
            sn_values.append(values)
        return sn_values
