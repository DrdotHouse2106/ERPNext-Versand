"""Bestandsseite für einen Lieferanten: seine Artikel in unseren Lagern, nur Mengen, keine Preise."""

import frappe
from frappe.rate_limiter import rate_limit
from frappe.utils import flt, format_datetime, now_datetime

no_cache = 1
sitemap = 0


def get_context(context):
	context.no_cache = 1
	context.no_header = context.no_breadcrumbs = 1
	headers = getattr(frappe.local, "response_headers", None)
	if headers is not None:
		headers["X-Robots-Tag"] = "noindex, nofollow"
		headers["Referrer-Policy"] = "no-referrer"
	supplier = find_supplier(frappe.form_dict.get("k"))
	context.title = "Bestand"
	context.valid = bool(supplier)
	if supplier:
		context.supplier_name = frappe.db.get_value("Supplier", supplier, "supplier_name")
		context.rows = stock_rows(supplier)
		context.as_of = format_datetime(now_datetime(), "dd.MM.yyyy HH:mm")


@rate_limit(limit=120, seconds=3600)
def find_supplier(key: str | None) -> str | None:
	if not key or len(key) != 40 or not key.isalnum():
		return None
	return frappe.db.get_value(
		"Dropshipper",
		{"stock_page_key": key, "show_stock_page": 1, "parenttype": "Versand Integration Settings"},
		"supplier",
	)


def stock_rows(supplier: str) -> list[dict]:
	warehouse = frappe.db.get_single_value("Versand Integration Settings", "dropship_warehouse") or ""
	return summarize(
		frappe.db.sql(
			"""SELECT i.name AS item_code, i.item_name, i.stock_uom,
			          COALESCE(SUM(b.actual_qty), 0) AS actual, COALESCE(SUM(b.reserved_qty), 0) AS reserved
			   FROM `tabItem Supplier` s
			   JOIN `tabItem` i ON i.name = s.parent AND i.disabled = 0 AND i.is_stock_item = 1 AND i.has_variants = 0
			   LEFT JOIN `tabBin` b ON b.item_code = i.name AND b.warehouse != %(warehouse)s
			   WHERE s.parenttype = 'Item' AND s.supplier = %(supplier)s
			   GROUP BY i.name, i.item_name, i.stock_uom
			   ORDER BY i.name""",
			{"supplier": supplier, "warehouse": warehouse},
			as_dict=True,
		)
	)


def summarize(rows) -> list[dict]:
	"""Verfügbar = Bestand minus Reserviertes, nie unter 0. Leeres zuerst, das muss nachkommen."""
	out = [
		{
			"item_code": r["item_code"],
			"item_name": r["item_name"],
			"uom": r["stock_uom"],
			"actual": flt(r["actual"]),
			"reserved": flt(r["reserved"]),
			"available": max(flt(r["actual"]) - flt(r["reserved"]), 0),
		}
		for r in rows
	]
	return sorted(out, key=lambda r: (r["available"] > 0, r["item_code"]))
