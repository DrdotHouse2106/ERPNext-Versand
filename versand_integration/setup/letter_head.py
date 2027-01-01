import frappe


def set_letter_head_from_absender(doc, method=None):
	"""Setzt den Briefkopf aus dem Versandabsender/der Marke. Ein von Hand gewählter bleibt, der
	Standard-Briefkopf nicht: Den trägt ERPNext selbst ein, bevor die Marke bekannt ist."""
	absender = doc.get("vi_versandabsender")
	current = doc.get("letter_head")
	if not absender or (current and not frappe.db.get_value("Letter Head", current, "is_default")):
		return
	letter_head = frappe.db.get_value("Versandabsender", absender, "letter_head")
	if letter_head:
		doc.letter_head = letter_head


def branding_name(doc):
	"""Marke eines Belegs für die Shopware-App (Hook ``ecommerce_branding_name``): der
	Versandabsender des Belegs, sonst der des verknüpften Auftrags, bei Angeboten der des Kunden,
	sonst (z. B. Bestellungen an Lieferanten) der Standard-Absender. Briefkopf, E-Mail-Absender,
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
	if doc.get("doctype") == "Quotation" and doc.get("quotation_to") == "Customer":
		absender = frappe.db.get_value("Customer", doc.get("party_name"), "vi_versandabsender")
		if absender:
			return absender
	if doc.get("doctype") in ("Quotation", "Purchase Order") and not doc.get("ecommerce_sales_channel_name"):
		return frappe.db.get_value("Versandabsender", {"is_default": 1, "disabled": 0}, "name") or ""
	return ""
