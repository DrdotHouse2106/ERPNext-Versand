"""Streckengeschäft: Der Lieferant trägt die Sendungsnummer über einen Link ein.

Der Link steht in der Mail an den Lieferanten (``send_to_dropship_supplier``),
gilt ``LINK_DAYS`` Tage und nimmt genau eine Eintragung an. Gespeichert wird
die Nummer am Lieferschein (``lr_no``, bei DPD zusätzlich der Tracking-Link);
danach gibt ecommerce_integrations die zurückgehaltene Versandmail frei.

Fehlt die Nummer nach ``REMIND_AFTER_WORKDAYS`` vollen Werktagen, meldet
``remind_missing_tracking`` das einmal (werktags 8 Uhr) an dieselben Empfänger
wie Zustellprobleme (Rolle ``tracking_notify_role``, optional per E-Mail).
"""

from __future__ import annotations

import hashlib
import hmac
import re
import time
from datetime import date, timedelta
from urllib.parse import quote, urlencode

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import add_days, cint, escape_html, get_url, get_url_to_form, getdate, nowdate
from frappe.utils.password import get_encryption_key

LINK_DAYS = 30
CARRIERS = {
	"DPD": "https://tracking.dpd.de/status/de_DE/parcel/{number}",
	"Kurier": None,
}
NUMBER_RE = re.compile(r"^[A-Za-z0-9 ./-]{3,40}$")
REMIND_AFTER_WORKDAYS = 2
SENT_MARKER = "An Lieferant zum Versand gesendet"
REMINDED_MARKER = "Hinweis: Lieferant hat noch keine Sendungsnummer eingetragen."


def mail_intro(text: str | None, dn) -> str:
	"""Anrede und Bitte an den Lieferanten als HTML, eigener Text oder Standard."""
	if not (text or "").strip():
		return "<p>{}</p>".format(_("Hallo,<br><br>bitte die Ware laut beigefügtem Lieferschein {0} verschicken.").format(dn.name))
	orders = ", ".join(sorted({i.against_sales_order for i in dn.items if i.against_sales_order}))
	text = text.strip().replace("{lieferschein}", dn.name).replace("{auftrag}", orders)
	return "<p>{}</p>".format(escape_html(text).replace("\n", "<br>"))


def mail_closing(text: str | None, dn) -> str:
	if not (text or "").strip():
		return "<p>{}</p>".format(_("Vielen Dank!"))
	name = frappe.db.get_value("Versandabsender", dn.get("vi_versandabsender"), "name2") if dn.get("vi_versandabsender") else None
	return "<p>{}{}</p>".format(_("Viele Grüße"), f"<br>{escape_html(name)}" if name else "")


def mail_sender(dn) -> str | None:
	"""Absenderadresse der Marke, wenn es dafür ein ausgehendes E-Mail-Konto gibt."""
	address = frappe.db.get_value("Versandabsender", dn.get("vi_versandabsender"), "email") if dn.get("vi_versandabsender") else None
	if address and frappe.db.exists("Email Account", {"email_id": address, "enable_outgoing": 1, "awaiting_password": 0}):
		return address
	return None


def make_link(delivery_note: str) -> str:
	expires = int(time.time()) + LINK_DAYS * 86400
	query = urlencode({"dn": delivery_note, "exp": expires, "sig": _signature(delivery_note, expires)})
	return get_url(f"/sendungsnummer?{query}")


def check_link(delivery_note: str, expires, signature: str) -> str | None:
	"""Fehlertext oder None, wenn der Link gültig ist."""
	try:
		expires = int(expires)
	except (TypeError, ValueError):
		return _("Der Link ist ungültig.")
	if not delivery_note or not hmac.compare_digest(_signature(delivery_note, expires), signature or ""):
		return _("Der Link ist ungültig.")
	if expires < time.time():
		return _("Der Link ist abgelaufen. Bitte die Sendungsnummer per E-Mail schicken.")
	if frappe.db.get_value("Delivery Note", delivery_note, "docstatus") != 1:
		return _("Der Lieferschein ist nicht mehr gültig.")
	if frappe.db.get_value("Delivery Note", delivery_note, "lr_no"):
		return _("Die Sendungsnummer ist bereits eingetragen. Vielen Dank!")
	return None


def valid_link(delivery_note: str, expires, signature: str) -> bool:
	"""Link echt, nicht abgelaufen, Lieferschein gebucht. Anders als ``check_link`` auch nach der Sendungsnummer."""
	try:
		expires = int(expires)
	except (TypeError, ValueError):
		return False
	return bool(
		delivery_note
		and hmac.compare_digest(_signature(delivery_note, expires), signature or "")
		and expires >= time.time()
		and frappe.db.get_value("Delivery Note", delivery_note, "docstatus") == 1
	)


INVOICE_PREFIX = "Lieferantenrechnung"
MAX_INVOICES = 3
MAX_INVOICE_BYTES = 10 * 1024 * 1024


def invoice_extension(data: bytes) -> str | None:
	"""pdf oder xml (E-Rechnung) am Inhalt erkannt, nicht am Dateinamen."""
	if data[:5] == b"%PDF-":
		return "pdf"
	head = data[:4000].lstrip(b"\xef\xbb\xbf \r\n\t")
	if head.startswith(b"<?xml") and (b"CrossIndustryInvoice" in head or b"urn:oasis:names:specification:ubl" in head):
		return "xml"
	return None


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=20, seconds=3600)
def upload_invoice(dn: str, exp: str, sig: str):
	"""Rechnung des Lieferanten zum Lieferschein, über denselben Link wie die Sendungsnummer."""
	if not valid_link(dn, exp, sig):
		frappe.throw(_("Der Link ist ungültig oder abgelaufen. Bitte die Rechnung per E-Mail schicken."))
	upload = frappe.request.files.get("rechnung")
	data = upload.stream.read(MAX_INVOICE_BYTES + 1) if upload else b""
	if len(data) > MAX_INVOICE_BYTES:
		frappe.throw(_("Die Datei darf höchstens 10 MB groß sein."))
	extension = invoice_extension(data)
	if not extension:
		frappe.throw(_("Bitte die Rechnung als PDF oder E-Rechnung (XML) hochladen."))
	frappe.db.get_value("Delivery Note", dn, "name", for_update=True)
	count = frappe.db.count(
		"File",
		{"attached_to_doctype": "Delivery Note", "attached_to_name": dn, "file_name": ["like", f"{INVOICE_PREFIX}%"]},
	)
	if count >= MAX_INVOICES:
		frappe.throw(_("Zu diesem Lieferschein sind schon Rechnungen hochgeladen. Bitte per E-Mail schicken."))
	file = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": f"{INVOICE_PREFIX} {dn}-{count + 1}.{extension}",
			"attached_to_doctype": "Delivery Note",
			"attached_to_name": dn,
			"is_private": 1,
			"content": data,
		}
	)
	file.flags.ignore_permissions = True
	file.insert()
	frappe.get_doc("Delivery Note", dn).add_comment("Info", _("Rechnung vom Lieferanten hochgeladen: {0}").format(file.file_name))
	for user in _notify_users(frappe.get_single("Versand Integration Settings")):
		frappe.get_doc(
			{
				"doctype": "Notification Log",
				"subject": _("Lieferantenrechnung zu {0} hochgeladen").format(dn),
				"for_user": user.name,
				"type": "Alert",
				"document_type": "Delivery Note",
				"document_name": dn,
			}
		).insert(ignore_permissions=True)
	return {"ok": True}


def get_summary(delivery_note: str) -> dict:
	"""Was der Lieferant zur Zuordnung sieht: Lieferschein, Bestellung, Artikel, Empfänger (Name, Ort)."""
	dn = frappe.get_doc("Delivery Note", delivery_note)
	# Versandkosten und andere Dienstleistungen gehören nicht ins Paket, Verkaufsstücklisten schon
	services = frappe.get_all(
		"Item", filters={"name": ["in", [i.item_code for i in dn.items]], "is_stock_item": 0}, pluck="name"
	)
	shipping = set(services) - set(frappe.get_all("Product Bundle", filters={"new_item_code": ["in", services]}, pluck="new_item_code"))
	city = ""
	if dn.shipping_address_name:
		city = " ".join(
			filter(None, frappe.db.get_value("Address", dn.shipping_address_name, ["pincode", "city"]) or [])
		)
	return {
		"delivery_note": dn.name,
		"order": dn.get("po_no") or next((i.against_sales_order for i in dn.items if i.against_sales_order), ""),
		"date": frappe.utils.formatdate(dn.posting_date),
		"recipient": dn.customer_name,
		"city": city,
		"items": [
			{"code": i.item_code, "name": i.item_name, "qty": f"{i.qty:g}", "uom": {"Nos": "Stk"}.get(i.uom, i.uom)}
			for i in dn.items
			if i.item_code not in shipping
		],
		"carriers": list(CARRIERS),
	}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=20, seconds=3600)
def submit_tracking(dn: str, exp: str, sig: str, carrier: str, number: str):
	error = check_link(dn, exp, sig)
	if error:
		frappe.throw(error)
	if carrier not in CARRIERS:
		frappe.throw(_("Bitte den Versanddienst auswählen."))
	number = (number or "").strip()
	if not NUMBER_RE.match(number):
		frappe.throw(_("Bitte eine gültige Sendungsnummer eingeben (3–40 Zeichen, Buchstaben und Ziffern)."))

	template = CARRIERS[carrier]
	values = {"lr_no": number if carrier == "DPD" else f"{carrier} {number}"}
	if template and frappe.get_meta("Delivery Note").has_field("vi_tracking_url"):
		values["vi_tracking_url"] = template.format(number=quote(number.replace(" ", "")))
	frappe.db.set_value("Delivery Note", dn, values, update_modified=False)
	frappe.get_doc("Delivery Note", dn).add_comment(
		"Info", _("Sendungsnummer vom Lieferanten eingetragen: {0} {1}").format(carrier, number)
	)
	if "ecommerce_integrations" in frappe.get_installed_apps():
		frappe.enqueue(
			"ecommerce_integrations.ecommerce_integrations.shipping_mail.release",
			delivery_note=dn,
			queue="short",
			enqueue_after_commit=True,
		)
	return {"ok": True}


def _signature(delivery_note: str, expires: int) -> str:
	key = get_encryption_key().encode()
	return hmac.new(key, f"strecke|{delivery_note}|{expires}".encode(), hashlib.sha256).hexdigest()[:40]


def full_workdays_between(start: date, end: date, holidays: set) -> int:
	"""Volle Werktage (Mo–Fr, ohne Feiertage) nach ``start`` und vor ``end``."""
	days, day = 0, start + timedelta(days=1)
	while day < end:
		if day.weekday() < 5 and day not in holidays:
			days += 1
		day += timedelta(days=1)
	return days


def remind_missing_tracking():
	"""Werktags 8 Uhr: Strecken-Lieferscheine ohne Sendungsnummer nach 2 vollen Werktagen melden."""
	settings = frappe.get_single("Versand Integration Settings")
	today = getdate(nowdate())
	# frappe.sendmail legt keine Communication an; Merkmal ist der Info-Kommentar
	# aus api.send_to_dropship_supplier.
	sent = frappe.get_all(
		"Comment",
		filters={
			"reference_doctype": "Delivery Note",
			"comment_type": "Info",
			"content": ["like", f"{SENT_MARKER}%"],
			"creation": [">=", add_days(today, -LINK_DAYS)],
		},
		fields=["reference_name", "creation"],
		order_by="creation asc",
	)
	holidays = _holidays()
	due = {}
	for c in sent:
		if full_workdays_between(getdate(c.creation), today, holidays) >= REMIND_AFTER_WORKDAYS:
			due.setdefault(c.reference_name, getdate(c.creation))
	if not due:
		return
	open_notes = frappe.get_all(
		"Delivery Note",
		filters={"name": ["in", list(due)], "docstatus": 1},
		fields=["name", "customer_name", "lr_no", "vi_sendungsnummer"],
	)
	open_notes = [d for d in open_notes if not (d.lr_no or d.vi_sendungsnummer)]
	if not open_notes:
		return
	reminded = set(
		frappe.get_all(
			"Comment",
			filters={
				"reference_doctype": "Delivery Note",
				"reference_name": ["in", [d.name for d in open_notes]],
				"content": REMINDED_MARKER,
			},
			pluck="reference_name",
		)
	)
	open_notes = [d for d in open_notes if d.name not in reminded]
	if not open_notes:
		return

	users = _notify_users(settings)
	lines = []
	for d in open_notes:
		lines.append(
			_("{0} ({1}), an Lieferant gesendet am {2}").format(
				d.name, escape_html(d.customer_name or ""), frappe.utils.formatdate(due[d.name])
			)
		)
		subject = _("Strecke: keine Sendungsnummer für {0}").format(d.name)
		for user in users:
			frappe.get_doc(
				{
					"doctype": "Notification Log",
					"subject": subject,
					"email_content": lines[-1],
					"for_user": user.name,
					"type": "Alert",
					"document_type": "Delivery Note",
					"document_name": d.name,
				}
			).insert(ignore_permissions=True)
		frappe.get_doc("Delivery Note", d.name).add_comment("Info", REMINDED_MARKER)

	if users and cint(settings.tracking_notify_email):
		items = "".join(
			f'<li><a href="{get_url_to_form("Delivery Note", d.name)}">{line}</a></li>'
			for d, line in zip(open_notes, lines, strict=True)
		)
		frappe.sendmail(
			recipients=[u.email or u.name for u in users],
			subject=_("Streckengeschäft: {0} Lieferschein(e) ohne Sendungsnummer").format(len(open_notes)),
			message="<p>{}</p><ul>{}</ul>".format(
				_("Der Lieferant hat nach {0} Werktagen noch keine Sendungsnummer eingetragen:").format(
					REMIND_AFTER_WORKDAYS
				),
				items,
			),
		)


def _notify_users(settings):
	role = settings.tracking_notify_role or "Stock Manager"
	holders = frappe.get_all("Has Role", filters={"role": role, "parenttype": "User"}, pluck="parent")
	if not holders:
		return []
	return frappe.get_all("User", filters={"name": ["in", holders], "enabled": 1}, fields=["name", "email"])


def _holidays() -> set:
	"""Feiertage aus der Feiertagsliste der Standardfirma; ohne Liste nur Wochenenden."""
	company = frappe.db.get_single_value("Global Defaults", "default_company")
	holiday_list = company and frappe.db.get_value("Company", company, "default_holiday_list")
	if not holiday_list:
		return set()
	return {getdate(d) for d in frappe.get_all("Holiday", filters={"parent": holiday_list}, pluck="holiday_date")}
