"""Dropshipper auf Knopfdruck: ein Lieferant verschickt einen Teil oder den ganzen Auftrag.

Drei Schritte, jeder für sich abgeschlossen, damit ein Fehler nichts doppelt auslöst:
1. ``create_delivery_note``: Lieferschein nur mit den Artikeln des Lieferanten, gebucht.
2. Etikett kaufen über den üblichen Dialog am Lieferschein.
3. ``send``: Lieferschein und Etikett per E-Mail und, falls eingerichtet, an Telegram.
"""

from __future__ import annotations

import frappe
import requests
from frappe import _
from frappe.utils import cint, escape_html, flt

TELEGRAM_URL = "https://api.telegram.org/bot{token}/sendDocument"
SENT_MARKER = "An Dropshipper gesendet"


def _settings():
	return frappe.get_single("Versand Integration Settings")


def _profile(settings, supplier: str):
	row = next((r for r in settings.dropshipper or [] if r.supplier == supplier), None)
	if not row:
		frappe.throw(_("{0} ist in den Versand Integration Settings nicht als Dropshipper eingetragen.").format(supplier))
	return row


def _supplier_items(codes, supplier: str) -> set:
	codes = [c for c in codes if c]
	if not codes:
		return set()
	return set(
		frappe.get_all(
			"Item Supplier",
			filters={"parenttype": "Item", "parent": ["in", codes], "supplier": supplier},
			pluck="parent",
		)
	)


def split_items(rows, supplier_codes: set, service_codes: set, first_delivery: bool) -> list:
	"""Positionen, die der Lieferant verschickt. Versandkosten und andere Leistungen gehören auf die erste Lieferung."""
	return [
		r for r in rows if r.item_code in supplier_codes or (first_delivery and r.item_code in service_codes)
	]


@frappe.whitelist()
def get_options(sales_order: str) -> list[dict]:
	"""Dropshipper, die offene Artikel dieses Auftrags liefern."""
	so = frappe.get_doc("Sales Order", sales_order)
	so.check_permission("read")
	open_rows = [i for i in so.items if flt(i.delivered_qty) < flt(i.qty)]
	out = []
	for row in _settings().dropshipper or []:
		codes = _supplier_items([i.item_code for i in open_rows], row.supplier)
		if codes:
			out.append(
				{
					"supplier": row.supplier,
					"name": frappe.db.get_value("Supplier", row.supplier, "supplier_name"),
					"items": [f"{flt(i.qty) - flt(i.delivered_qty):g} × {i.item_code} {i.item_name}" for i in open_rows if i.item_code in codes],
				}
			)
	return out


@frappe.whitelist()
def create_delivery_note(sales_order: str, supplier: str, allow_unpaid: int = 0) -> str:
	from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note

	from versand_integration.strecke_auto import unpaid_orders

	settings = _settings()
	_profile(settings, supplier)
	if not settings.dropship_warehouse:
		frappe.throw(_("Bitte in den Versand Integration Settings das Lager für Dropshipping eintragen."))
	# Doppelklick: zweiter Aufruf wartet hier und findet danach nichts Offenes mehr
	frappe.db.get_value("Sales Order", sales_order, "name", for_update=True)
	dn = make_delivery_note(sales_order)
	dn.check_permission("create")
	unpaid = unpaid_orders(dn)
	if unpaid and not cint(allow_unpaid):
		frappe.throw(_("Noch nicht bezahlt: {0}. Es wurde kein Lieferschein angelegt.").format(", ".join(unpaid)))

	codes = {i.item_code for i in dn.items}
	supplier_codes = _supplier_items(codes, supplier)
	service_codes = set(frappe.get_all("Item", filters={"name": ["in", list(codes)], "is_stock_item": 0}, pluck="name"))
	service_codes -= set(
		frappe.get_all("Product Bundle", filters={"new_item_code": ["in", list(codes)]}, pluck="new_item_code")
	)
	first = not frappe.db.exists("Delivery Note Item", {"against_sales_order": sales_order, "docstatus": 1})
	items = split_items(dn.items, supplier_codes, service_codes, first)
	if not any(i.item_code in supplier_codes for i in items):
		frappe.throw(_("Dieser Auftrag hat keine offenen Artikel von diesem Lieferanten."))
	for i in items:
		i.warehouse = settings.dropship_warehouse
	dn.set("items", items)
	dn.insert()
	dn.submit()
	dn.add_comment("Info", _("Dropshipper: {0}").format(frappe.db.get_value("Supplier", supplier, "supplier_name")))
	return dn.name


@frappe.whitelist()
def get_suppliers(delivery_note: str) -> list[dict]:
	"""Dropshipper eines Lieferscheins, mit Vorschlag fürs Etikett. Es zählen nur Artikel aus dem
	Dropshipping-Lager: Dieselben Artikel aus dem eigenen Lager verschicken wir selbst."""
	dn = frappe.get_doc("Delivery Note", delivery_note)
	dn.check_permission("read")
	settings = _settings()
	codes = [i.item_code for i in dn.items if settings.dropship_warehouse and i.warehouse == settings.dropship_warehouse]
	out = []
	for row in settings.dropshipper or []:
		if _supplier_items(codes, row.supplier):
			out.append(
				{
					"supplier": row.supplier,
					"name": frappe.db.get_value("Supplier", row.supplier, "supplier_name"),
					"carrier": row.carrier,
					"product": row.product,
					"weight": row.weight,
					"telegram": bool(row.telegram_chat_id),
				}
			)
	return out


@frappe.whitelist()
def send(delivery_note: str, supplier: str, note: str | None = None, allow_unpaid: int = 0) -> dict:
	"""Lieferschein und vorhandenes Etikett an den Lieferanten. Ohne Etikett mit Link für die Sendungsnummer."""
	from versand_integration.strecke import LINK_DAYS, mail_closing, mail_intro, mail_sender, make_link
	from versand_integration.strecke_auto import unpaid_orders

	settings = _settings()
	row = _profile(settings, supplier)
	dn = frappe.get_doc("Delivery Note", delivery_note)
	dn.check_permission("email")
	if dn.docstatus != 1:
		frappe.throw(_("Der Lieferschein muss gebucht sein."))
	unpaid = unpaid_orders(dn)
	if unpaid and not cint(allow_unpaid):
		frappe.throw(_("Noch nicht bezahlt: {0}. Nicht an den Lieferanten gesendet.").format(", ".join(unpaid)))

	label_url = frappe.db.get_value("Versandsendung", {"delivery_note": dn.name, "docstatus": 1}, "label_file")
	if row.carrier and not label_url:
		frappe.throw(_("Es gibt noch kein Versandetikett. Bitte zuerst »Versandetikett erstellen«."))

	attachments = [
		frappe.attach_print(
			"Delivery Note", dn.name, file_name=f"Lieferschein {dn.name}", print_format=settings.strecke_print_format
		)
	]
	body = mail_intro(row.mail_text, dn)
	if label_url:
		label = frappe.get_doc("File", {"file_url": label_url})
		attachments.append({"fname": f"Versandetikett {dn.name}.pdf", "fcontent": label.get_content()})
		body += "<p><b>{}</b></p>".format(_("Bitte das beigefügte Versandetikett verwenden und den Lieferschein beilegen."))
	else:
		body += '<p>{}<br><a href="{}">{}</a></p>'.format(
			_("Die Sendungsnummer bitte nach dem Versand hier eintragen, die Rechnung kann auf derselben Seite hochgeladen werden (gültig {0} Tage):").format(LINK_DAYS),
			make_link(dn.name),
			_("Sendungsnummer und Rechnung"),
		)
	if note:
		body += "<p>{}</p>".format(escape_html(note).replace("\n", "<br>"))
	body += mail_closing(row.mail_text, dn)

	frappe.sendmail(
		recipients=[row.email],
		subject=_("Bitte verschicken: Lieferschein {0}").format(dn.name),
		message=body,
		sender=mail_sender(dn),
		attachments=attachments,
		reference_doctype="Delivery Note",
		reference_name=dn.name,
	)
	telegram = bool(row.telegram_chat_id and settings.get_password("telegram_bot_token", raise_exception=False))
	if telegram:
		frappe.enqueue(
			"versand_integration.dropship.send_telegram",
			queue="short",
			enqueue_after_commit=True,
			delivery_note=dn.name,
			chat_id=row.telegram_chat_id,
			label_url=label_url,
			print_format=settings.strecke_print_format,
		)
	dn.add_comment(
		"Info", f"{SENT_MARKER}: {row.email}" + (", Telegram" if telegram else "") + (", mit Etikett" if label_url else "")
	)
	return {"label": bool(label_url), "telegram": telegram}


def send_telegram(delivery_note: str, chat_id: str, label_url: str | None, print_format: str | None):
	"""Zwei getrennte PDF-Dateien, damit der Empfänger sie auf verschiedene Drucker geben kann.

	Der Bot-Token steht in der Adresse: Fehlertexte von ``requests`` nie ungefiltert protokollieren."""
	token = _settings().get_password("telegram_bot_token")
	pdf = frappe.attach_print("Delivery Note", delivery_note, file_name="ls", print_format=print_format)["fcontent"]
	files = [(f"Lieferschein {delivery_note}.pdf", pdf)]
	if label_url:
		files.append((f"Versandetikett {delivery_note}.pdf", frappe.get_doc("File", {"file_url": label_url}).get_content()))
	for name, content in files:
		try:
			resp = requests.post(
				TELEGRAM_URL.format(token=token),
				data={"chat_id": chat_id, "caption": name.removesuffix(".pdf")},
				files={"document": (name, content, "application/pdf")},
				timeout=60,
			)
			error = None if resp.ok else f"HTTP {resp.status_code}: {resp.text[:300]}"
		except requests.RequestException as exc:
			error = type(exc).__name__
		if error:
			frappe.log_error(title=f"Telegram {delivery_note}", message=f"{name}: {error}")
			frappe.get_doc("Delivery Note", delivery_note).add_comment(
				"Info", f"Telegram fehlgeschlagen: {name}. Die E-Mail ist unabhängig davon verschickt."
			)
