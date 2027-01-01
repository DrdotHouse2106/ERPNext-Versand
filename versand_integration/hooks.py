app_name = "versand_integration"
app_title = "Versand Integration"
app_publisher = "Marcel Ulber"
app_description = "Versandetiketten direkt über Carrier-APIs (DHL Parcel DE Shipping v2)."
app_email = "drdothouse@gmail.com"
app_license = "MIT"

# Wir verlinken auf Delivery Note / Address / Customer aus ERPNext.
required_apps = ["frappe/erpnext"]

# ---------------------------------------------------------------------------
# Client-Skripte
# ---------------------------------------------------------------------------
doctype_js = {
	"Delivery Note": "public/js/delivery_note.js",
	"Sales Order": "public/js/sales_order.js",
}

# ---------------------------------------------------------------------------
# Doc-Events: Briefkopf/Logo aus dem Versandabsender (Marke) übernehmen
# ---------------------------------------------------------------------------
_set_letter_head = "versand_integration.setup.letter_head.set_letter_head_from_absender"
# Marke für Rechnungs-/Auftragslayout und E-Mails der Shopware-App (ecommerce_integrations)
ecommerce_branding_name = ["versand_integration.setup.letter_head.branding_name"]

doc_events = {
	"Sales Order": {"validate": _set_letter_head},
	"Delivery Note": {"validate": _set_letter_head},
	"Sales Invoice": {"validate": _set_letter_head},
}

# ---------------------------------------------------------------------------
# Zeitgesteuert: Sendungsverfolgung
# ---------------------------------------------------------------------------
scheduler_events = {
	"hourly_long": ["versand_integration.tracking.poll_open_shipments"],
	"cron": {
		"0 8 * * 1-5": ["versand_integration.strecke.remind_missing_tracking"],
		"*/15 * * * *": ["versand_integration.strecke_auto.forward_paid_orders"],
	},
}

# ---------------------------------------------------------------------------
# Installation / Migration
# ---------------------------------------------------------------------------
after_install = "versand_integration.setup.install.after_install"
after_migrate = "versand_integration.setup.install.after_migrate"
before_uninstall = "versand_integration.setup.install.before_uninstall"

# ---------------------------------------------------------------------------
# Fixtures (die Custom Fields werden zusätzlich in after_install angelegt,
# die Fixtures sorgen für saubere Versionierung / Export).
# ---------------------------------------------------------------------------
fixtures = [
	{
		"dt": "Custom Field",
		"filters": [["name", "in", [
			"Delivery Note-vi_versand_section",
			"Delivery Note-vi_versandsendung",
			"Delivery Note-vi_column_break_versand",
			"Delivery Note-vi_sendungsnummer",
			"Delivery Note-vi_tracking_url",
			"Delivery Note-vi_tracking_note",
			"Delivery Note-vi_versandabsender",
			"Delivery Note-vi_tracking_status",
			"Delivery Note-vi_tracking_delivered_on",
			"Sales Order-vi_versandabsender",
			"Sales Invoice-vi_versandabsender",
			"Customer-vi_versandabsender",
		]]],
	},
	{
		"dt": "Workspace",
		"filters": [["name", "in", ["Versand"]]],
	},
	{
		"dt": "Workspace Sidebar",
		"filters": [["name", "in", ["Versand"]]],
	},
]
