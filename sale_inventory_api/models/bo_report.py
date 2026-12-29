import json
from datetime import timedelta
import logging
from odoo import api, Command, fields, models, _
from odoo.exceptions import UserError, ValidationError
from odoo.addons.sale_inventory_api.API.post_sale_inventory import PostSaleInventory

_logger = logging.getLogger(__name__)


class BOReport(models.Model):
    _name = "bo.report"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _description = "B&O report"
    _order = "date_start desc, id"

    name = fields.Char(
        string="Name", required=True, readonly=True, default=lambda self: _("New")
    )
    date_start = fields.Date(string="Start Date", required=True)
    date_end = fields.Date(string="End Date", required=True)
    report_type_id = fields.Many2one(
        "bo.report.type", string="Report Type", required=True, ondelete="cascade"
    )
    report_type_technical_name = fields.Char(
        string="Report Type Technical Name", related="report_type_id.technical_name"
    )
    status = fields.Selection(
        [
            ("draft", "Draft"),
            ("error", "Error"),
            ("correct", "Correct"),
            ("sent", "Sent"),
            ("fail", "Fail"),
            ("deleted", "Deleted"),
        ],
        string="Status",
        required=True,
        readonly=True,
        tracking=True,
        default="draft",
    )
    report_line_sale_ids = fields.One2many(
        "bo.report.line.sale", "report_id", string="Report Sale Lines"
    )
    report_line_quant_ids = fields.One2many(
        "bo.report.line.quant", "report_id", string="Report Inventory Lines"
    )
    body = fields.Text(string="Data", readonly=True)
    url = fields.Char(string="URL", readonly=True)
    upload_reference_guid = fields.Char(string="Upload Reference Guid", readonly=True)
    error_msg = fields.Text(string="Error", readonly=True)
    company_id = fields.Many2one(
        "res.company",
        string="Company",
        required=True,
        default=lambda self: self.env.company,
        ondelete="cascade",
    )

    @api.constrains("date_start", "date_end")
    def no_date_overlap(self):
        """
        Forbid two reports of the same type and company to cover the same day, as the data would
        be sent twice.

        :raise ValidationError: if another report overlaps this one
        """
        for report in self:
            overlap_report = self.get_bo_report_overlap(
                report.date_start,
                report.date_end,
                report.report_type_id.id,
                report.company_id.id,
                report.id,
            )
            if overlap_report:
                raise ValidationError(
                    _("At least two B&O reports overlap each other. %s")
                    % overlap_report.mapped("name")
                )

    @api.model
    def get_bo_report_overlap(
        self, date_start, date_end, report_type_id, company_id, report_id=False
    ):
        """
        Search the reports of the same type and company that share at least one day with the period.

        :param report_id: ID of a report to ignore, usually the one being checked
        :return: overlapping ``bo.report`` records
        """
        domain = [
            ("date_start", "<=", date_end),
            ("date_end", ">=", date_start),
            ("report_type_id", "=", report_type_id),
            ("company_id", "=", company_id),
        ]
        if report_id:
            domain.append(("id", "!=", report_id))
        overlap_report = self.env["bo.report"].search(domain)
        return overlap_report

    @api.model_create_multi
    def create(self, vals_list):
        """
        Name the reports with the sequence, based on their start date.

        :return: created ``bo.report`` records
        """
        for vals in vals_list:
            if "company_id" in vals:
                self = self.with_company(vals["company_id"])
            if vals.get("name", _("New")) == _("New"):
                seq_date = (
                    fields.Datetime.context_timestamp(
                        self, fields.Datetime.to_datetime(vals["date_start"])
                    )
                    if "date_start" in vals
                    else None
                )
                context = (
                    {"ir_sequence_date": seq_date.strftime("%Y-%m-%d")}
                    if seq_date
                    else {}
                )
                vals["name"] = self.env["ir.sequence"].with_context(
                    context
                ).next_by_code("bo.report", sequence_date=seq_date) or _("New")
        return super().create(vals_list)

    def generate_sale_data(self):
        """
        Replace the sale lines of the report with the B&O products invoiced during its period, from
        sale orders and POS orders. Lines that are already in another report are skipped.
        """
        self.ensure_one()
        # CLEAR LINES
        list_values = [Command.clear()]
        bo_report_line = self.env["bo.report.line.sale"].search(
            [("report_id", "!=", self.id)]
        )
        # SALE ORDER
        sale_lines_in_report = bo_report_line.sale_line_id
        sale_order_lines = self.env["sale.order.line"].search(
            [
                ("order_id.state", "=", "sale"),
                ("product_id", "!=", False),
                ("product_id.is_api_b_and_o_compliant", "=", True),
                ("qty_invoiced", ">", 0),
                ("invoice_date", "!=", False),
                ("invoice_date", ">=", self.date_start),
                ("invoice_date", "<=", self.date_end),
                ("id", "not in", sale_lines_in_report.ids),
                ("company_id", "=", self.company_id.id),
            ]
        )
        for sale_line in sale_order_lines:
            sn_values = sale_line.prepare_bo_report_line(self)
            list_values.extend([Command.create(values) for values in sn_values])
        # POS ORDER
        pos_order_line_in_report = bo_report_line.pos_order_line_id
        pos_order_lines = self.env["pos.order.line"].search(
            [
                # An invoiced order stays "paid" until its session is closed
                "|",
                ("order_id.state", "=", "done"),
                "&",
                ("order_id.state", "=", "paid"),
                ("order_id.account_move", "!=", False),
                ("product_id", "!=", False),
                ("product_id.is_api_b_and_o_compliant", "=", True),
                ("qty", ">", 0),
                ("order_id.date_order", "!=", False),
                ("order_id.date_order", ">=", self.date_start),
                ("order_id.date_order", "<=", self.date_end),
                ("id", "not in", pos_order_line_in_report.ids),
                ("company_id", "=", self.company_id.id),
            ]
        )
        for pos_line in pos_order_lines:
            pos_line_list_values = pos_line.prepare_bo_report_line(self)
            list_values.extend(
                Command.create(values) for values in pos_line_list_values
            )
        self.sudo().write({"report_line_sale_ids": list_values})

    def generate_inventory_data(self):
        """
        Replace the inventory lines of the report with the B&O products currently in stock.
        """
        self.ensure_one()
        quants = self.env["stock.quant"].search(
            [
                ("inventory_quantity_set", "=", False),
                ("company_id", "=", self.company_id.id),
                ("product_id.active", "=", True),
                ("product_id.is_api_b_and_o_compliant", "=", True),
                ("quantity", ">", 0),
                ("location_id.usage", "in", ["internal", "transit"]),
            ]
        )
        list_values = [Command.clear()]
        for quant in quants:
            quant_list_values = quant.prepare_bo_report_line(self)
            list_values.extend([Command.create(values) for values in quant_list_values])
        self.sudo().write({"report_line_quant_ids": list_values})

    def generate_data(self):
        """
        Reload the lines of the reports that are not sent yet, and set them back to draft.
        """
        for report in self.filtered(lambda r: r.status != "sent"):
            if report.report_type_technical_name == "Sell-Out Sales":
                report.generate_sale_data()
            elif report.report_type_technical_name == "Sell-Out Inventory":
                report.generate_inventory_data()
            report.sudo().status = "draft"

    def check_data_validity(self):
        """
        Check every line of the reports that are not sent yet, and set the reports to
        "Correct" or "Error" accordingly.
        """
        for report in self.filtered(lambda r: r.status != "sent"):
            for line in report.report_line_sale_ids:
                line.check_data_validity()
            for line in report.report_line_quant_ids:
                line.check_data_validity()
            if any(line.error for line in report.report_line_sale_ids) or any(
                line.error for line in report.report_line_quant_ids
            ):
                report.sudo().status = "error"
            else:
                report.sudo().status = "correct"

    def prepare_json_body(self):
        """
        Build the body of the request and keep a copy on the report. Without any line, only the
        period is given, to tell B&O that there is no data.

        :return: dictionary to send to B&O
        """
        self.ensure_one()
        body = {
            "fileTypeName": self.report_type_technical_name,
        }
        data = []
        lines = self.env["bo.report.line.abstract"]
        if self.report_type_technical_name == "Sell-Out Sales":
            lines = self.report_line_sale_ids
        elif self.report_type_technical_name == "Sell-Out Inventory":
            lines = self.report_line_quant_ids
        for line in lines:
            values = line.prepare_api_json_values()
            if values:
                data.append(values)
        if data:
            body.update({"data": data})
        else:
            body.update(
                {
                    "startDate": self.date_start.strftime("%Y-%m-%d"),
                    "endDate": self.date_end.strftime("%Y-%m-%d"),
                }
            )
        self.sudo().body = json.dumps(body)
        return body

    def send_data(self):
        """
        Check the reports and send the correct ones to B&O. The status becomes "Sent" or "Fail".

        :return: True
        :raise UserError: if the API is not fully configured on the company
        """
        self.check_data_validity()
        for report in self.filtered(
            lambda r: r.status in ["correct", "fail"] and not r.upload_reference_guid
        ):
            body = report.prepare_json_body()
            base_url = report.company_id.get_api_bo_url()
            if body.get("data", False):
                url_endpoint = report.report_type_id.url_endpoint
            else:
                url_endpoint = report.report_type_id.url_no_data_endpoint
            if not report.company_id.b_and_o_api_id:
                raise UserError(
                    _("B&O API ID is missing for company %s.") % report.company_id.name
                )
            api_id = report.company_id.b_and_o_api_id
            url = url_endpoint.format(baseUrl=base_url, apiId=api_id)
            report.sudo().url = url
            request_sent = report.send_request(url, body)
            if request_sent:
                report.sudo().status = "sent"
            else:
                report.sudo().status = "fail"
        return True

    def delete_data(self):
        """
        Ask B&O to delete the data already uploaded for these reports.

        :return: True
        """
        for report in self.filtered(
            lambda r: r.status in ["sent", "fail"] and r.upload_reference_guid
        ):
            base_url = report.company_id.get_api_bo_url()
            url_delete_endpoint = report.report_type_id.url_delete_endpoint
            if url_delete_endpoint:
                api_id = report.company_id.b_and_o_api_id
                url = url_delete_endpoint.format(
                    baseUrl=base_url,
                    apiId=api_id,
                    uploadReferenceGuid=report.upload_reference_guid,
                )
                report.sudo().url = url
                request_sent = report.send_request(url, method_name="DELETE")
                if request_sent:
                    report.sudo().status = "deleted"
                else:
                    report.sudo().status = "fail"
        return True

    def send_request(self, url, body=False, method_name="POST"):
        """
        Send the HTTP request to B&O and store the upload reference, or the error message.

        :param url: full URL of the endpoint
        :param body: dictionary to send, not used to delete
        :param method_name: "POST" or "DELETE"
        :return: True if B&O accepted the request, False otherwise
        """
        self.ensure_one()
        post_sale_inventory_api = PostSaleInventory(
            self.company_id,
            url,
        )
        try:
            response = post_sale_inventory_api.api_send_data(
                body=body, method_name=method_name
            )
            if response.status_code != 200:
                error_message = response.json().get("message", "No message provided")
                self.error_msg = error_message
                return False
            else:
                self.upload_reference_guid = response.json().get(
                    "uploadReferenceId", False
                )
                return True
        except Exception as e:
            self.error_msg = e
            return False

    @api.model
    def send_data_by_cron(self, bo_report_type_name):
        """
        Retry the reports that are not sent, then create and send the new ones for each active company:
        one sale report per week from the start date up to today minus the time delta, or one
        inventory report for the current week (also shifted by the time delta).

        :param bo_report_type_name: technical name of the report type
        :raise UserError: if the report type does not exist or is not supported
        """
        # Try to send unsent report
        existing_bo_reports = (
            self.env["bo.report"]
            .sudo()
            .search(
                [
                    ("report_type_id.technical_name", "=", bo_report_type_name),
                    ("status", "!=", "sent"),
                ]
            )
        )
        existing_bo_reports.send_data()
        companies = (
            self.env["res.company"].sudo().search([("b_and_o_api_active", "=", True)])
        )
        report_type = self.env["bo.report.type"].search(
            [("technical_name", "=", bo_report_type_name)], limit=1
        )
        if not report_type:
            raise UserError(
                _("No report type found with technical name %s.") % bo_report_type_name
            )
        for company in companies:
            if bo_report_type_name == "Sell-Out Sales":
                start_date = company.b_and_o_api_start_date
                if start_date:
                    # Create one sale report per week until we reach the end date.
                    end_date = fields.Date.today() - timedelta(
                        days=company.b_and_o_api_time_delta
                    )
                    current_date = start_date
                    while current_date <= end_date:
                        days_until_sunday = 6 - current_date.weekday()
                        end_of_week = current_date + timedelta(days=days_until_sunday)
                        values = {
                            "date_start": current_date,
                            "date_end": end_of_week,
                            "company_id": company.id,
                            "report_type_id": report_type.id,
                        }
                        self.sudo().generate_report(values)
                        current_date = end_of_week + timedelta(days=1)
                    # Save the date we reach, this way we will start from this point next time.
                    company.sudo().b_and_o_api_start_date = current_date
            elif bo_report_type_name == "Sell-Out Inventory":
                today = fields.Date.today() - timedelta(
                    days=company.b_and_o_api_time_delta
                )
                days_until_sunday = 6 - today.weekday()
                end_of_week = today + timedelta(days=days_until_sunday)
                start_week = today - timedelta(days=today.weekday())
                values = {
                    "date_start": start_week,
                    "date_end": end_of_week,
                    "company_id": company.id,
                    "report_type_id": report_type.id,
                }
                self.sudo().generate_report(values)
            else:
                raise UserError(
                    _(
                        "Report type technical name unsupported %s."
                        % bo_report_type_name
                    )
                )

    def reset_to_draft(self):
        """
        Set the report back to draft, so that it can be reloaded after a deletion.
        """
        self.ensure_one()
        self.sudo().status = "draft"

    @api.model
    def generate_report(self, values):
        """
        Create, fill and send a report, unless its period is already covered. Errors are only logged,
        so that one failing report does not stop the scheduled action.

        :param values: values of the ``bo.report`` to create
        """
        try:
            overlap_report = self.get_bo_report_overlap(
                values["date_start"],
                values["date_end"],
                values["report_type_id"],
                values["company_id"],
            )
            if not overlap_report:
                bo_report = self.env["bo.report"].create(values)
                bo_report.generate_data()
                bo_report.send_data()
            else:
                _logger.warning(
                    "At least two B&O reports overlap each other. %s"
                    % overlap_report.mapped("name")
                )
        except Exception as e:
            _logger.warning(
                "Failed to generate B&O report with those values: %s\n%s" % (values, e)
            )
