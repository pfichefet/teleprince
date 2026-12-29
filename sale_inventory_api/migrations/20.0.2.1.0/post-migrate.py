import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """
    Attach the existing groups to the new privilege (they are noupdate data, so the XML does
    not do it) and fill the invoice date of the lines that missed it when their invoice was posted.
    """
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    privilege = env.ref("sale_inventory_api.res_groups_privilege_b_and_o_api")
    for xmlid in ("b_and_o_group_user", "b_and_o_group_manager"):
        group = env.ref(f"sale_inventory_api.{xmlid}", raise_if_not_found=False)
        if group:
            group.privilege_id = privilege

    lines = env["sale.order.line"].search(
        [
            ("invoice_date", "=", False),
            ("invoice_lines.parent_state", "=", "posted"),
        ]
    )
    env.add_to_compute(lines._fields["invoice_date"], lines)
    lines.flush_recordset(["invoice_date"])
    _logger.info("B&O API: invoice date filled on %s sale order lines", len(lines))
