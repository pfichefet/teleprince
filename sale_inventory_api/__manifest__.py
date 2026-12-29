{
    "name": "B&O Rest API",
    "version": "20.0.2.1.0",
    "summary": "Send sale and inventory reports to B&O through the REST API",
    "sequence": 10,
    "author": "The Fish Consulting",
    "website": "https://thefishconsulting.be",
    "description": """
B&O REST API
============
Send the sales and the inventory of Bang & Olufsen products to B&O through its REST API.

Key features:

- Sales report (Sell-Out Sales): products invoiced during the period, from sale orders and
  Point of Sale orders, with their serial numbers. A line is never reported twice.
- Inventory report (Sell-Out Inventory): products in stock, split between sellable, reserved
  and display quantities. Display locations are flagged on the stock locations.
- B&O products: a product is selected automatically when one of its vendors is flagged as a B&O
  supplier. It can also be selected manually on the product form.
- Validation before sending: product reference, quantity, store identifier and serial number are
  checked, and the lines in error are highlighted with the reason.
- Scheduled actions: reports are created and sent every week, and the ones not sent are retried.
- Follow-up: each report keeps its status, the data sent and the error returned by B&O. Data
  already sent can be deleted at B&O from the report.
- Multi-company: the API key, API ID, store, environment, start date and time delta are set per
  company. The store identifier can also be set per warehouse.
- Access rights: User (read the reports) and Administrator (manage the reports and the settings).
- Neutralization: on a neutralized database (staging or test copy), the API is disabled and its
  credentials are erased, so that no data can be sent to B&O.

Configuration:

1. Give the B&O API Administrator access to the users in charge.
2. In B&O API > Configuration > Settings, activate the API and fill in the URLs, the API key, the
   API ID, the store, the start date and the environment.
3. Flag the B&O vendors on their contact form, and check the products to send.
4. Set the store identifier on the warehouses, and flag the display locations.
    """,
    "category": "Sales/Sales",
    "depends": ["sale_stock", "purchase", "pos_sale_stock"],
    "external_dependencies": {},
    "data": [
        # Data
        "data/bo_report_type.xml",
        "data/ir_cron.xml",
        "data/ir_sequence.xml",
        # Security
        "security/b_and_o_api_security.xml",
        "security/ir.access.csv",
        # Views
        "views/res_config_settings_views.xml",
        "views/bo_report_type_views.xml",
        "views/bo_report_views.xml",
        "views/stock_warehouse_views.xml",
        "views/res_partner_views.xml",
        "views/product_template_views.xml",
        "views/sale_order_views.xml",
        "views/stock_location_views.xml",
        "views/menu.xml",
    ],
    "price": 0.0,
    "currency": "EUR",
    "support": "contact@thefishconsulting.be",
    "license": "LGPL-3",
    "installable": True,
    "application": True,
    "auto_install": False,
}
