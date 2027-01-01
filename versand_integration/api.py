"""Öffentliche (whitelisted) Endpunkte für UI-Aktionen."""

import frappe
from frappe import _
from frappe.utils import cint, flt

# Obergrenze für die Wochen-Sammelbuchung. Jeder Tag erzeugt einen echten
# Carrier-Auftrag (Kosten, bei Deutsche Post eine Portokasse-Abbuchung) -
# der Endpunkt ist whitelisted und damit auch direkt aufrufbar, nicht nur
# über den Button, der immer 5 schickt.
MAX_WEEK_SHIPMENTS = 10


@frappe.whitelist()
def create_shipment_from_delivery_note(
	delivery_note: str,
	create_label: int = 1,
	carrier: str = "DHL",
	versandabsender: str | None = None,
	product: str | None = None,
	weight: float | None = None,
	gogreen_plus: int = 0,
	print_label: int = 0,
):
	"""Erzeugt (oder findet) eine Versandsendung zum Lieferschein und – optional –
	direkt das Versandetikett, auf Wunsch gleich mit Druckauftrag.

	``product`` ist je Carrier das DHL-/DPD-Produkt bzw. der Produktcode der Internetmarke.
	Aufruf vom Button »Versandetikett erstellen« im Lieferschein.
	"""
	if not frappe.has_permission("Delivery Note", "read", doc=delivery_note):
		frappe.throw(_("Keine Berechtigung für diesen Lieferschein."), frappe.PermissionError)

	dn = frappe.get_doc("Delivery Note", delivery_note)
	if dn.docstatus != 1:
		frappe.throw(_("Der Lieferschein muss gebucht sein."))

	# Lieferschein-Zeile bis zum Ende dieser Transaktion sperren, BEVOR wir nach
	# einer vorhandenen Versandsendung suchen. Ohne diese Sperre finden zwei
	# parallele Aufrufe (Doppelklick, zwei Tabs) beide kein `existing`, legen
	# beide eine Versandsendung an und kaufen beide ein Etikett - der
	# for_update-Schutz in Versandsendung.create_label() greift dort nicht, weil
	# es zwei verschiedene Dokumente sind.
	frappe.db.get_value("Delivery Note", delivery_note, "name", for_update=True)

	existing = frappe.db.get_value(
		"Versandsendung",
		{"delivery_note": delivery_note, "docstatus": ["<", 2]},
		"name",
	)
	if existing:
		doc = frappe.get_doc("Versandsendung", existing)
	else:
		if not frappe.has_permission("Versandsendung", "create"):
			frappe.throw(_("Keine Berechtigung, Versandsendungen anzulegen."), frappe.PermissionError)
		doc = frappe.new_doc("Versandsendung")
		doc.delivery_note = delivery_note
		doc.carrier = carrier or "DHL"
		if versandabsender:
			doc.versandabsender = versandabsender
		_set_product(doc, product)
		if flt(weight) > 0:
			doc.total_weight = flt(weight)
		if doc.carrier == "DHL" and cint(gogreen_plus):
			doc.service_gogreen_plus = 1
		doc.insert()

	# doc.create_label() prueft selbst nochmal Schreibrecht (siehe
	# Versandsendung.create_label) - wichtig, weil `doc` hier auch die bereits
	# existierende Sendung eines anderen Nutzers sein kann.
	if cint(create_label) and doc.status != "Etikett erstellt":
		doc.create_label()
		if cint(print_label):
			_print_label(doc)

	return {
		"name": doc.name,
		"status": doc.status,
		"shipment_number": doc.shipment_number,
		"tracking_url": doc.tracking_url,
		"label_file": doc.label_file,
	}


def _set_product(doc, product: str | None):
	if not product:
		return
	if doc.carrier == "DPD":
		doc.dpd_product = product
	elif doc.carrier == "Deutsche Post":
		doc.dp_product_code = product
		# Ohne festen Betrag nähme die Internetmarke den Standardbetrag aus den Settings
		doc.dp_franking_cent = frappe.db.get_value("Deutsche Post Produkt", product, "price_cent")
	else:
		doc.product = product


def _print_label(doc):
	"""Etikett an den Druckdienst geben (DocType »Druckauftrag«, falls vorhanden). Ein Fehler hier darf das
	schon gekaufte Etikett nicht zurückrollen."""
	printer = frappe.db.get_single_value("Versand Integration Settings", "label_drucker")
	if not (printer and doc.label_file and frappe.db.exists("DocType", "Druckauftrag")):
		return
	frappe.db.savepoint("etikett_druck")
	try:
		frappe.get_doc(
			{
				"doctype": "Druckauftrag",
				"drucker": printer,
				"status": "Neu",
				"anzahl": 1,
				"referenz_doctype": doc.doctype,
				"referenz_name": doc.name,
				"datei": doc.label_file,
			}
		).insert()
		frappe.msgprint(_("Etikett an Drucker »{0}« gesendet.").format(printer), alert=True, indicator="green")
	except Exception:  # noqa: BLE001 - Drucken ist Beiwerk, das Etikett ist schon bezahlt
		frappe.db.rollback(save_point="etikett_druck")
		frappe.log_error(title=f"Etikettendruck {doc.name}", message=frappe.get_traceback())
		frappe.msgprint(_("Etikett erstellt, aber nicht gedruckt. Bitte von Hand drucken."), indicator="orange")


@frappe.whitelist()
def get_label_options():
	"""Auswahl für den Dialog »Versandetikett erstellen«."""
	frappe.has_permission("Versandsendung", "create", throw=True)
	from versand_integration.carriers.dhl.constants import LABELS as DHL_LABELS
	from versand_integration.carriers.dpd.constants import LABELS as DPD_LABELS

	return {
		"DHL": [{"value": x, "label": x} for x in DHL_LABELS],
		"DPD": [{"value": x, "label": x} for x in DPD_LABELS],
		"Deutsche Post": [
			{"value": p.name, "label": "{} – {} €".format(p.title, f"{(p.price_cent or 0) / 100:.2f}".replace(".", ","))}
			for p in frappe.get_all(
				"Deutsche Post Produkt", filters={"disabled": 0}, fields=["name", "title", "price_cent"], order_by="price_cent asc"
			)
		],
		"defaults": {
			"DHL": frappe.db.get_single_value("DHL Settings", "default_product"),
			"DPD": frappe.db.get_single_value("DPD Settings", "default_product"),
			"Deutsche Post": frappe.db.get_single_value("Deutsche Post Settings", "default_product_code"),
		},
		"printer": frappe.db.get_single_value("Versand Integration Settings", "label_drucker"),
	}


@frappe.whitelist()
def get_shipment_for_delivery_note(delivery_note: str):
	if not frappe.has_permission("Delivery Note", "read", doc=delivery_note):
		frappe.throw(_("Keine Berechtigung für diesen Lieferschein."), frappe.PermissionError)

	name = frappe.db.get_value(
		"Versandsendung",
		{"delivery_note": delivery_note, "docstatus": ["<", 2]},
		"name",
	)
	return name


@frappe.whitelist()
def create_week_shipments(source: str, create_label: int = 1, count: int = 5):
	"""Dupliziert eine (i. d. R. DPD-)Versandsendung für die nächsten `count`
	Werktage (Mo-Fr, Wochenende übersprungen) mit je eigenem Abholtag
	(`dpd_pickup_date`) und erstellt optional direkt die Etiketten.

	Aufruf vom Button »Für die ganze Woche buchen« an der Versandsendung.
	Ein fehlgeschlagener Tag bricht die übrigen nicht ab - jeder Tag wird
	einzeln zurückgemeldet.
	"""
	from versand_integration.carriers.dpd.pickup import next_business_days

	# Quellsendung bis zum Transaktionsende sperren: zwei parallele Aufrufe
	# wuerden sonst beide bis zu `count` Etiketten kaufen.
	frappe.db.get_value("Versandsendung", source, "name", for_update=True)
	src = frappe.get_doc("Versandsendung", source)
	src.check_permission("read")
	if not frappe.has_permission("Versandsendung", "create"):
		frappe.throw(_("Keine Berechtigung, Versandsendungen anzulegen."), frappe.PermissionError)

	# Der Abholtag wird über DPD-Felder gesteuert (dpd_pickup_option/-date) -
	# für andere Carrier würde diese Funktion nur stumpf N Etiketten kaufen.
	if src.carrier != "DPD":
		frappe.throw(
			_("»Für die ganze Woche buchen« gibt es nur für DPD-Sendungen (diese Sendung: {0}).").format(
				src.carrier
			)
		)

	count = cint(count) or 5
	if count < 1 or count > MAX_WEEK_SHIPMENTS:
		frappe.throw(
			_("Anzahl muss zwischen 1 und {0} liegen – jeder Tag löst einen echten Versandauftrag aus.").format(
				MAX_WEEK_SHIPMENTS
			)
		)

	results = []
	for day in next_business_days(count):
		new_doc = frappe.copy_doc(src)
		new_doc.dpd_pickup_option = "Wunschtag"
		new_doc.dpd_pickup_date = day
		new_doc.insert()

		entry = {"name": new_doc.name, "date": str(day)}
		if cint(create_label):
			try:
				new_doc.create_label()
			except Exception as exc:  # noqa: BLE001 - create_label() throws ValidationError, nicht CarrierError direkt (siehe dessen eigenen Fehlerpfad)
				entry["error"] = str(exc)
		entry["status"] = new_doc.status
		entry["shipment_number"] = new_doc.shipment_number
		results.append(entry)

	return results


@frappe.whitelist()
def send_to_dropship_supplier(
	delivery_note: str, own_label: int = 0, note: str | None = None, allow_unpaid: int = 0
):
	"""Streckengeschäft: Lieferschein per E-Mail an den Lieferanten, der verschickt.

	Mit ``own_label`` wird vorher ein eigenes Etikett (Carrier und Absender aus den
	Versand Integration Settings) erstellt und mitgeschickt – z. B. fürs Ausland,
	wo der eigene Tarif günstiger ist als der des Lieferanten. Unbezahlte
	Shop-Aufträge gehen nur mit ``allow_unpaid`` raus.
	"""
	settings = frappe.get_single("Versand Integration Settings")
	if not settings.strecke_email:
		frappe.throw(_("In den Versand Integration Settings ist keine E-Mail für das Streckengeschäft hinterlegt."))
	dn = frappe.get_doc("Delivery Note", delivery_note)
	dn.check_permission("email")
	from versand_integration.strecke import mail_closing, mail_intro, mail_sender
	from versand_integration.strecke_auto import unpaid_orders

	unpaid = unpaid_orders(dn)
	if unpaid and not cint(allow_unpaid):
		frappe.throw(_("Noch nicht bezahlt: {0}. Nicht an den Lieferanten gesendet.").format(", ".join(unpaid)))

	attachments = [
		frappe.attach_print(
			"Delivery Note", dn.name, file_name=f"Lieferschein {dn.name}", print_format=settings.strecke_print_format
		)
	]
	label_info = ""
	if cint(own_label):
		res = create_shipment_from_delivery_note(
			dn.name, 1, settings.strecke_carrier or "DPD", settings.strecke_versandabsender
		)
		if not res.get("label_file"):
			frappe.throw(_("Etikett konnte nicht erstellt werden, siehe Versandsendung {0}.").format(res["name"]))
		label = frappe.get_doc("File", {"file_url": res["label_file"]})
		attachments.append({"fname": f"Versandetikett {dn.name}.pdf", "fcontent": label.get_content()})
		label_info = _("Bitte mit dem beigefügten Versandetikett verschicken (Sendungsnummer {0}).").format(
			res.get("shipment_number") or ""
		)

	body = mail_intro(settings.strecke_text, dn)
	if label_info:
		body += f"<p><b>{frappe.utils.escape_html(label_info)}</b></p>"
	else:
		from versand_integration.strecke import LINK_DAYS, make_link

		link = make_link(dn.name)
		body += "<p>{}<br><a href=\"{}\">{}</a></p>".format(
			_("Die Sendungsnummer bitte nach dem Versand hier eintragen, die Rechnung kann auf derselben Seite hochgeladen werden (gültig {0} Tage):").format(LINK_DAYS),
			link,
			_("Sendungsnummer und Rechnung"),
		)
	if note:
		body += "<p>{}</p>".format(frappe.utils.escape_html(note).replace("\n", "<br>"))
	body += mail_closing(settings.strecke_text, dn)

	frappe.sendmail(
		recipients=[settings.strecke_email],
		subject=_("Bitte verschicken: Lieferschein {0}").format(dn.name),
		message=body,
		sender=mail_sender(dn),
		attachments=attachments,
		reference_doctype="Delivery Note",
		reference_name=dn.name,
	)
	dn.add_comment(
		"Info",
		_("An Lieferant zum Versand gesendet ({0}){1}.").format(
			settings.strecke_email, _(", mit eigenem Etikett") if label_info else ""
		),
	)
	return {"own_label": bool(label_info)}
