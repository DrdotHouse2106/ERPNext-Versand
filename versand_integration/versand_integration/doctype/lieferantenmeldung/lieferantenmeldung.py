import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, flt, getdate, nowdate

from versand_integration.lieferant import size_fields

BUYING_LIST = "Standard Buying"


class Lieferantenmeldung(Document):
	@frappe.whitelist()
	def uebernehmen(self, item_code: str | None = None, item_group: str | None = None) -> str:
		"""EK-Änderung oder neuen Artikel in die Stammdaten übernehmen."""
		self.check_permission("write")
		frappe.db.get_value(self.doctype, self.name, "name", for_update=True)
		if frappe.db.get_value(self.doctype, self.name, "status") != "Offen":
			frappe.throw(_("Diese Meldung ist schon bearbeitet."))
		if self.art == "Neuer Artikel":
			self._create_item(item_code, item_group)
		if self.art in ("EK-Änderung", "Neuer Artikel"):
			self._set_price()
		self.status = "Übernommen"
		self.save()
		return self.item or ""

	def _create_item(self, item_code: str | None, item_group: str | None):
		item_code = (item_code or "").strip()
		if not item_code or not item_group:
			frappe.throw(_("Bitte Artikelnummer und Artikelgruppe angeben."))
		sizes = {"item_length": self.laenge, "item_width": self.breite, "item_height": self.hoehe}
		item = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": item_code,
				"item_name": self.titel,
				"item_group": item_group,
				"stock_uom": frappe.db.get_single_value("Stock Settings", "stock_uom") or "Nos",
				"is_stock_item": 1,
				"description": frappe.utils.escape_html(self.beschreibung or self.titel).replace("\n", "<br>"),
				"weight_per_unit": flt(self.gewicht),
				"weight_uom": "Kg" if flt(self.gewicht) else None,
				"supplier_items": [{"supplier": self.supplier}],
				**{f: flt(sizes[f]) for f in size_fields()},
			}
		).insert()
		for n, file in enumerate(
			frappe.get_all(
				"File",
				filters={"attached_to_doctype": self.doctype, "attached_to_name": self.name},
				pluck="name",
				order_by="creation asc",
			)
		):
			source = frappe.get_doc("File", file)
			copy = frappe.get_doc(
				{
					"doctype": "File",
					"file_name": f"{frappe.scrub(item_code)}-{n + 1}.jpg",
					"attached_to_doctype": "Item",
					"attached_to_name": item.name,
					"is_private": 0,
					"content": source.get_content(),
				}
			).insert()
			if n == 0:
				item.db_set("image", copy.file_url)
		self.item = item.name

	def _set_price(self):
		if flt(self.neuer_ek) <= 0:
			return
		start = getdate(self.gueltig_ab or nowdate())
		for p in frappe.get_all(
			"Item Price",
			filters={"item_code": self.item, "price_list": BUYING_LIST, "supplier": self.supplier},
			fields=["name", "valid_from", "valid_upto"],
		):
			if p.valid_from and getdate(p.valid_from) >= start:
				frappe.throw(_("Es gibt schon einen EK ab {0}. Bitte dort von Hand ändern.").format(frappe.format(p.valid_from, "Date")))
			if not p.valid_upto or getdate(p.valid_upto) >= start:
				doc = frappe.get_doc("Item Price", p.name)
				doc.valid_upto = add_days(start, -1)
				doc.save()
		frappe.get_doc(
			{
				"doctype": "Item Price",
				"item_code": self.item,
				"price_list": BUYING_LIST,
				"supplier": self.supplier,
				"price_list_rate": flt(self.neuer_ek),
				"valid_from": start,
			}
		).insert()
