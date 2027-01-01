import frappe
from frappe.model.document import Document
from frappe.utils import get_url


class VersandIntegrationSettings(Document):
	def validate(self):
		for row in self.dropshipper or []:
			if not row.show_stock_page:
				row.stock_page_key = row.stock_page_url = None
				continue
			if not row.stock_page_key:
				row.stock_page_key = frappe.generate_hash(length=40)
			row.stock_page_url = get_url(f"/bestand?k={row.stock_page_key}")
