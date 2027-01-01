import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

CUSTOM_FIELDS = {
	"Delivery Note": [
		{
			"fieldname": "vi_versand_section",
			"label": "Versand / Versandetikett",
			"fieldtype": "Section Break",
			"insert_after": "customer_name",
			"collapsible": 1,
		},
		{
			"fieldname": "vi_versandsendung",
			"label": "Versandsendung",
			"fieldtype": "Link",
			"options": "Versandsendung",
			"insert_after": "vi_versand_section",
			"read_only": 1,
			"no_copy": 1,
		},
		{
			"fieldname": "vi_column_break_versand",
			"fieldtype": "Column Break",
			"insert_after": "vi_versandsendung",
		},
		{
			"fieldname": "vi_sendungsnummer",
			"label": "Sendungsnummer",
			"fieldtype": "Data",
			"insert_after": "vi_column_break_versand",
			"read_only": 1,
			"no_copy": 1,
		},
		{
			"fieldname": "vi_tracking_url",
			"label": "Sendungsverfolgung",
			"fieldtype": "Data",
			"options": "URL",
			"insert_after": "vi_sendungsnummer",
			"read_only": 1,
			"no_copy": 1,
		},
		{
			"fieldname": "vi_tracking_note",
			"label": "Hinweis zur Sendungsverfolgung",
			"fieldtype": "Small Text",
			"insert_after": "vi_tracking_url",
			"read_only": 1,
			"no_copy": 1,
			"print_hide": 1,
		},
		{
			"fieldname": "vi_versandabsender",
			"label": "Versandabsender / Marke",
			"fieldtype": "Link",
			"options": "Versandabsender",
			"insert_after": "vi_tracking_note",
			"fetch_from": "customer.vi_versandabsender",
			"fetch_if_empty": 1,
		},
		{
			"fieldname": "vi_tracking_status",
			"label": "Tracking-Status",
			"fieldtype": "Data",
			"insert_after": "vi_versandabsender",
			"read_only": 1,
			"no_copy": 1,
			"in_standard_filter": 1,
		},
		{
			"fieldname": "vi_tracking_delivered_on",
			"label": "Zugestellt am",
			"fieldtype": "Datetime",
			"insert_after": "vi_tracking_status",
			"read_only": 1,
			"no_copy": 1,
		},
	],
	"Sales Order": [
		{
			"fieldname": "vi_versandabsender",
			"label": "Versandabsender / Marke",
			"fieldtype": "Link",
			"options": "Versandabsender",
			"insert_after": "customer_name",
			"fetch_from": "customer.vi_versandabsender",
			"fetch_if_empty": 1,
		}
	],
	"Sales Invoice": [
		{
			"fieldname": "vi_versandabsender",
			"label": "Versandabsender / Marke",
			"fieldtype": "Link",
			"options": "Versandabsender",
			"insert_after": "customer_name",
			"fetch_from": "customer.vi_versandabsender",
			"fetch_if_empty": 1,
		}
	],
	"Customer": [
		{
			"fieldname": "vi_versandabsender",
			"label": "Versandabsender / Marke",
			"fieldtype": "Link",
			"options": "Versandabsender",
			"insert_after": "default_price_list",
			"description": "Vorbelegung für Aufträge, Lieferscheine und Versandetiketten dieses Kunden.",
		}
	],
}


SINGLETONS = (
	"DHL Settings",
	"DPD Settings",
	"Deutsche Post Settings",
	"Versand Integration Settings",
)


def after_install():
	create_custom_fields(CUSTOM_FIELDS, ignore_validate=True)
	_ensure_singletons()
	_allow_tracking_after_submit()


def after_migrate():
	create_custom_fields(CUSTOM_FIELDS, ignore_validate=True)
	_ensure_singletons()
	_allow_tracking_after_submit()


def _allow_tracking_after_submit():
	"""Die Sendungsnummer kommt oft erst nach dem Buchen (Lieferant, Kurier): „Transportbeleg-Nr.“
	am gebuchten Lieferschein änderbar machen. Das Speichern löst die zurückgehaltene Versandmail aus."""
	from frappe.custom.doctype.property_setter.property_setter import make_property_setter

	make_property_setter(
		"Delivery Note", "lr_no", "allow_on_submit", 1, "Check", validate_fields_for_doctype=False
	)


def before_uninstall():
	"""Custom Fields wieder entfernen, damit die Delivery Note sauber bleibt."""
	for doctype, fields in CUSTOM_FIELDS.items():
		for field in fields:
			name = f"{doctype}-{field['fieldname']}"
			if frappe.db.exists("Custom Field", name):
				frappe.delete_doc("Custom Field", name, ignore_permissions=True, force=True)


def _ensure_singletons():
	for doctype in SINGLETONS:
		if not frappe.db.exists(doctype, doctype):
			doc = frappe.get_doc({"doctype": doctype})
			doc.flags.ignore_permissions = True
			doc.insert(ignore_if_duplicate=True)
