import requests
from odoo import _
from odoo.exceptions import UserError


class PostSaleInventory:
    """
    A wrapper around the bang-olufsen.
    """

    def __init__(self, company, url, time_between_requests=0.6):
        """
        Check that the company can use the API and keep its key.

        :param company: ``res.company`` that sends the data
        :param url: full URL of the endpoint
        :param time_between_requests: seconds to leave between requests (stored, not enforced yet)
        :raise UserError: if the API is not active or has no key on the company
        """
        if not company.b_and_o_api_active:
            raise UserError(
                _("B&O API is not actviated for this company %s.") % company.name
            )
        if not company.b_and_o_api_key:
            raise UserError(_("B&O API key is missing for company %s.") % company.name)
        self.key = company.b_and_o_api_key
        self.url = url
        self.time_between_requests = time_between_requests
        self.last_request_timestamp = None

    def api_send_data(self, body=False, method_name="POST"):
        """
        Send the request to B&O.

        :param body: dictionary to send as JSON, not used to delete
        :param method_name: "POST" or "DELETE"
        :return: HTTP response
        :raise UserError: if B&O cannot be reached
        """
        headers = {
            "Content-Type": "application/json",
            "Ocp-Apim-Subscription-Key": self.key,
        }
        try:
            if method_name == "POST":
                response = requests.post(self.url, json=body, headers=headers)
            else:
                response = requests.delete(self.url, headers=headers)
            return response
        except Exception as e:
            raise UserError(f"Received Exception while calling api: {e}")
