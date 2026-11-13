import frappe


def set_letter_head_from_absender(doc, method=None):
	"""Setzt den Briefkopf aus dem Versandabsender/der Marke – nur wenn noch keiner gewählt ist."""
	absender = doc.get("vi_versandabsender")
	if not absender or doc.get("letter_head"):
		return
	letter_head = frappe.db.get_value("Versandabsender", absender, "letter_head")
	if letter_head:
		doc.letter_head = letter_head


def branding_name(doc):
	"""Marke eines Belegs für die Shopware-App (Hook ``ecommerce_branding_name``): der
	Versandabsender des Belegs, sonst der des verknüpften Auftrags. Briefkopf, E-Mail-Absender,
	Rechnungslayout und Versandlabel kommen so aus derselben Quelle."""
	absender = doc.get("vi_versandabsender")
	if absender:
		return absender
	for row in doc.get("items") or []:
		so = row.get("sales_order") or row.get("against_sales_order")
		if so:
			absender = frappe.db.get_value("Sales Order", so, "vi_versandabsender")
			if absender:
				return absender
	return ""
