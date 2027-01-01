"""Streckengeschäft: bezahlte Shop-Aufträge automatisch an den Lieferanten weiterleiten.

Läuft alle 15 Minuten, wenn in den Versand Integration Settings eingeschaltet.
Je Auftrag: Lieferschein anlegen und buchen, dann ``send_to_dropship_supplier``.
Unbezahlte Aufträge warten. Was ein Mensch ansehen muss (Ausland, Kommentar,
gemischte Ware, Fehler), wird einmal gemeldet und danach nicht mehr angefasst.
"""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint

PAID = "Paid"
SKIPPED_MARKER = "Nicht automatisch an den Lieferanten weitergeleitet"


def skip_reason(codes: set, supplier_codes: set, country: str | None, comment: str | None) -> str | None:
	"""Warum ein bezahlter Auftrag nicht automatisch rausgeht. None = weiterleiten, "" = geht uns nichts an."""
	if not codes & supplier_codes:
		return ""
	if codes - supplier_codes:
		return "enthält auch Ware aus dem eigenen Lager"
	if country != "Germany":
		return "Lieferung ins Ausland"
	if (comment or "").strip():
		return "Kundenkommentar vorhanden"
	return None


def unpaid_orders(dn) -> list[str]:
	"""Shop-Aufträge hinter dem Lieferschein, deren Zahlung nicht eingegangen ist."""
	names = {i.against_sales_order for i in dn.items if i.against_sales_order}
	if not names or not frappe.get_meta("Sales Order").has_field("shopware_payment_status"):
		return []
	rows = frappe.get_all(
		"Sales Order",
		filters={"name": ["in", list(names)], "shopware_order_id": ["is", "set"]},
		fields=["name", "shopware_payment_status"],
	)
	return [r.name for r in rows if r.shopware_payment_status != PAID]


def forward_paid_orders():
	settings = frappe.get_single("Versand Integration Settings")
	if not (cint(settings.strecke_auto) and settings.strecke_lieferant and settings.strecke_email):
		return
	if not frappe.get_meta("Sales Order").has_field("shopware_payment_status"):
		return
	orders = frappe.get_all(
		"Sales Order",
		filters={
			"docstatus": 1,
			"status": ["in", ["To Deliver and Bill", "To Deliver"]],
			"per_delivered": 0,
			"shopware_order_id": ["is", "set"],
			"shopware_payment_status": PAID,
		},
		pluck="name",
		order_by="creation asc",
	)
	for name in orders:
		try:
			_forward(name, settings)
			frappe.db.commit()
		except Exception:  # noqa: BLE001 - ein fehlerhafter Auftrag darf die übrigen nicht aufhalten
			frappe.db.rollback()
			frappe.log_error(title=f"Strecke: Weiterleitung {name}", message=frappe.get_traceback())
			_report(name, "Fehler, siehe Error Log", settings)
			frappe.db.commit()


def _forward(name: str, settings):
	# Sperre gegen einen zweiten Lauf; danach erst prüfen, ob schon etwas da ist.
	frappe.db.get_value("Sales Order", name, "name", for_update=True)
	# Auch ein stornierter Lieferschein zählt: Dann hat ihn schon jemand in der Hand, nicht erneut verschicken.
	if frappe.db.exists("Delivery Note Item", {"against_sales_order": name}):
		return
	if frappe.db.exists(
		"Comment",
		{"reference_doctype": "Sales Order", "reference_name": name, "content": ["like", f"{SKIPPED_MARKER}%"]},
	):
		return
	so = frappe.get_doc("Sales Order", name)
	codes = {i.item_code for i in so.items}
	goods = set(frappe.get_all("Item", filters={"name": ["in", list(codes)], "is_stock_item": 1}, pluck="name"))
	# Stücklisten haben selbst keinen Bestand, sind aber Ware
	goods |= set(frappe.get_all("Product Bundle", filters={"new_item_code": ["in", list(codes)]}, pluck="new_item_code"))
	supplier_codes = set(
		frappe.get_all(
			"Item Supplier",
			filters={"parenttype": "Item", "parent": ["in", list(goods)], "supplier": settings.strecke_lieferant},
			pluck="parent",
		)
	)
	address = so.shipping_address_name or so.customer_address
	country = frappe.db.get_value("Address", address, "country") if address else None
	reason = skip_reason(goods, supplier_codes, country, so.get("ecommerce_customer_comment"))
	if reason is not None:
		if reason:
			_report(name, reason, settings)
		return

	from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note

	from versand_integration.api import send_to_dropship_supplier

	dn = make_delivery_note(name)
	dn.insert()
	dn.submit()
	send_to_dropship_supplier(dn.name)


def _report(name: str, reason: str, settings):
	from versand_integration.strecke import _notify_users

	frappe.get_doc("Sales Order", name).add_comment("Info", f"{SKIPPED_MARKER}: {reason}.")
	for user in _notify_users(settings):
		frappe.get_doc(
			{
				"doctype": "Notification Log",
				"subject": _("Auftrag {0} bitte von Hand weiterleiten: {1}").format(name, reason),
				"for_user": user.name,
				"type": "Alert",
				"document_type": "Sales Order",
				"document_name": name,
			}
		).insert(ignore_permissions=True)
