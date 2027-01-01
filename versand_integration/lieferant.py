"""Seite für Lieferanten (/lieferant): Bestand, EK, neue Artikel, Sendungen, Wünsche.

Zugang nur mit Anmeldung. Welcher Lieferant jemand ist, steht allein in Supplier → Portal Users;
alle Funktionen lesen ihn dort und nehmen nie einen Lieferanten vom Browser an. Preise und neue
Artikel werden nur als »Lieferantenmeldung« eingereicht. Direkt in den Artikel schreibt allein
``set_measures``, und nur Gewicht und Maße, die dort noch fehlen.
"""

from __future__ import annotations

import io

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import flt, getdate, nowdate

MAX_IMAGES = 8
MAX_BYTES = 12 * 1024 * 1024
MAX_EDGE = 2400
BUYING_LIST = "Standard Buying"
SIZE_LABELS = {"item_length": "Länge", "item_width": "Breite", "item_height": "Höhe"}


def current_supplier(throw: bool = True) -> str | None:
	supplier = None
	if frappe.session.user != "Guest":
		supplier = frappe.db.get_value("Portal User", {"user": frappe.session.user, "parenttype": "Supplier"}, "parent")
		if supplier and frappe.db.get_value("Supplier", supplier, "disabled"):
			supplier = None
	if not supplier and throw:
		frappe.throw(_("Kein Zugang."), frappe.PermissionError)
	return supplier


def _own_items(supplier: str) -> set:
	return set(frappe.get_all("Item Supplier", filters={"parenttype": "Item", "supplier": supplier}, pluck="parent"))


def current_prices(supplier: str) -> dict:
	today, out = getdate(nowdate()), {}
	for p in frappe.get_all(
		"Item Price",
		filters={"price_list": BUYING_LIST, "supplier": supplier},
		fields=["item_code", "price_list_rate", "valid_from", "valid_upto"],
		order_by="valid_from asc",
	):
		if (not p.valid_from or getdate(p.valid_from) <= today) and (not p.valid_upto or getdate(p.valid_upto) >= today):
			out[p.item_code] = flt(p.price_list_rate)
	return out


def page_data() -> dict:
	from versand_integration.www.bestand import stock_rows

	supplier = current_supplier()
	prices = current_prices(supplier)
	rows = stock_rows(supplier)
	sizes = measures([r["item_code"] for r in rows])
	for r in rows:
		r["ek"] = prices.get(r["item_code"])
		r["masse"] = sizes.get(r["item_code"], {})
		r["masse_fehlt"] = not all(r["masse"].values())
	return {
		"supplier_name": frappe.db.get_value("Supplier", supplier, "supplier_name"),
		"rows": rows,
		"shipments": shipments(supplier),
		"reports": frappe.get_all(
			"Lieferantenmeldung",
			filters={"supplier": supplier},
			fields=["name", "art", "titel", "item", "neuer_ek", "status", "antwort", "creation"],
			order_by="creation desc",
			limit=30,
		),
	}


def size_fields() -> list[str]:
	"""Länge, Breite, Höhe in cm am Artikel, soweit die Felder dort angelegt sind."""
	meta = frappe.get_meta("Item")
	return [f for f in ("item_length", "item_width", "item_height") if meta.has_field(f)]


def measures(item_codes: list[str]) -> dict:
	"""{Artikel: {"gewicht": Gramm, "item_length": cm, …}}, 0 = fehlt."""
	sizes, out = size_fields(), {}
	if not item_codes:
		return out
	for i in frappe.get_all(
		"Item", filters={"name": ["in", item_codes]}, fields=["name", "weight_per_unit", "weight_uom", *sizes]
	):
		out[i.name] = {"gewicht": grams(i.weight_per_unit, i.weight_uom), **{f: flt(i[f]) for f in sizes}}
	return out


def grams(weight, uom: str | None) -> float:
	return round(flt(weight) * (1 if (uom or "").lower() in ("gram", "g", "gramm") else 1000), 1)


def shipments(supplier: str) -> list[dict]:
	"""Gebuchte Lieferscheine, die dieser Lieferant verschickt: Artikel aus dem Dropshipping-Lager."""
	warehouse = frappe.db.get_single_value("Versand Integration Settings", "dropship_warehouse")
	if not warehouse:
		return []
	return frappe.db.sql(
		"""SELECT DISTINCT dn.name, dn.posting_date, dn.customer_name, dn.creation,
		          (SELECT vs.label_file FROM `tabVersandsendung` vs
		           WHERE vs.delivery_note = dn.name AND vs.docstatus = 1 LIMIT 1) IS NOT NULL AS has_label
		   FROM `tabDelivery Note` dn
		   JOIN `tabDelivery Note Item` i ON i.parent = dn.name AND i.warehouse = %(warehouse)s
		   JOIN `tabItem Supplier` s ON s.parent = i.item_code AND s.parenttype = 'Item' AND s.supplier = %(supplier)s
		   WHERE dn.docstatus = 1 AND dn.is_return = 0 AND dn.posting_date >= DATE_SUB(CURDATE(), INTERVAL 60 DAY)
		   ORDER BY dn.creation DESC LIMIT 100""",
		{"warehouse": warehouse, "supplier": supplier},
		as_dict=True,
	)


@frappe.whitelist(methods=["GET"])
def get_shipments() -> list[dict]:
	"""Für ein eigenes Druckprogramm des Lieferanten (API-Schlüssel seines Benutzers)."""
	return [
		{"lieferschein": s.name, "datum": str(s.posting_date), "etikett": bool(s.has_label)}
		for s in shipments(current_supplier())
	]


@frappe.whitelist(methods=["GET"])
def download(delivery_note: str, was: str = "lieferschein"):
	if delivery_note not in {s.name for s in shipments(current_supplier())}:
		frappe.throw(_("Kein Zugang."), frappe.PermissionError)
	if was == "etikett":
		url = frappe.db.get_value("Versandsendung", {"delivery_note": delivery_note, "docstatus": 1}, "label_file")
		if not url:
			frappe.throw(_("Zu dieser Sendung gibt es kein Etikett."))
		content = frappe.get_doc("File", {"file_url": url}).get_content()
	else:
		was = "lieferschein"
		fmt = frappe.db.get_single_value("Versand Integration Settings", "strecke_print_format") or None
		# Der Zugriff ist oben geprüft; der Portal-Benutzer selbst darf keine Lieferscheine lesen
		frappe.flags.ignore_print_permissions = True
		try:
			content = frappe.attach_print("Delivery Note", delivery_note, print_format=fmt)["fcontent"]
		finally:
			frappe.flags.ignore_print_permissions = False
	frappe.local.response.filename = f"{was}-{delivery_note}.pdf"
	frappe.local.response.filecontent = content
	frappe.local.response.type = "pdf"


def _report(**values) -> str:
	doc = frappe.get_doc(
		{"doctype": "Lieferantenmeldung", "status": "Offen", "eingereicht_von": frappe.session.user, **values}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	return doc.name


def _notify(name: str):
	from versand_integration.strecke import _notify_users

	doc = frappe.get_doc("Lieferantenmeldung", name)
	who = frappe.db.get_value("Supplier", doc.supplier, "supplier_name")
	for user in _notify_users(frappe.get_single("Versand Integration Settings")):
		frappe.get_doc(
			{
				"doctype": "Notification Log",
				"subject": f"{doc.art} von {who}: {doc.titel}",
				"for_user": user.name,
				"type": "Alert",
				"document_type": doc.doctype,
				"document_name": doc.name,
			}
		).insert(ignore_permissions=True)


def _number(value, label: str, maximum: float) -> float:
	try:
		number = float(str(value or "").strip().replace("€", "").strip().replace(",", "."))
	except ValueError:
		number = 0
	if not 0 < number <= maximum:
		frappe.throw(_("{0}: bitte eine gültige Zahl eingeben.").format(label))
	return round(number, 4)


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=100, seconds=3600)
def change_price(item_code: str, ek: str, gueltig_ab: str | None = None):
	supplier = current_supplier()
	if item_code not in _own_items(supplier):
		frappe.throw(_("Kein Zugang."), frappe.PermissionError)
	start = max(getdate(gueltig_ab or nowdate()), getdate(nowdate()))
	if frappe.db.exists("Lieferantenmeldung", {"supplier": supplier, "item": item_code, "art": "EK-Änderung", "status": "Offen"}):
		frappe.throw(_("Für diesen Artikel liegt schon ein neuer EK zur Prüfung."))
	_notify(
		_report(
			supplier=supplier,
			art="EK-Änderung",
			item=item_code,
			titel=frappe.db.get_value("Item", item_code, "item_name"),
			alter_ek=current_prices(supplier).get(item_code),
			neuer_ek=_number(ek, "EK", 100000),
			gueltig_ab=start,
		)
	)
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=300, seconds=3600)
def set_measures(
	item_code: str,
	gewicht: str | None = None,
	item_length: str | None = None,
	item_width: str | None = None,
	item_height: str | None = None,
):
	"""Fehlendes Gewicht (Gramm) und fehlende Maße (cm) nachtragen. Vorhandene Werte bleiben."""
	if item_code not in _own_items(current_supplier()):
		frappe.throw(_("Kein Zugang."), frappe.PermissionError)
	frappe.db.get_value("Item", item_code, "name", for_update=True)
	given = {"gewicht": gewicht, "item_length": item_length, "item_width": item_width, "item_height": item_height}
	values, note = {}, []
	for field, present in measures([item_code])[item_code].items():
		if present or not (given[field] or "").strip():
			continue
		if field == "gewicht":
			weight = _number(given[field], "Gewicht", 100000)
			values.update(weight_per_unit=weight / 1000, weight_uom="Kg")
			note.append(f"{weight:g} g")
		else:
			values[field] = _number(given[field], SIZE_LABELS[field], 500)
			note.append(f"{SIZE_LABELS[field]} {values[field]:g} cm")
	if not values:
		frappe.throw(_("Bitte mindestens einen fehlenden Wert eintragen."))
	frappe.db.set_value("Item", item_code, values)
	frappe.get_doc("Item", item_code).add_comment(
		"Info", _("Vom Lieferanten nachgetragen ({0}): {1}").format(frappe.session.user, ", ".join(note))
	)
	return {"ok": True}


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=30, seconds=3600)
def new_item(
	titel: str,
	ek: str,
	beschreibung: str | None = None,
	gewicht: str | None = None,
	laenge: str | None = None,
	breite: str | None = None,
	hoehe: str | None = None,
):
	supplier = current_supplier()
	titel = (titel or "").strip()[:140]
	if not titel:
		frappe.throw(_("Bitte einen Titel eingeben."))
	images = [clean_image(f.stream.read(MAX_BYTES + 1)) for f in frappe.request.files.getlist("fotos")[: MAX_IMAGES + 1] if f.filename]
	if len(images) > MAX_IMAGES:
		frappe.throw(_("Höchstens {0} Fotos.").format(MAX_IMAGES))
	name = _report(
		supplier=supplier,
		art="Neuer Artikel",
		titel=titel,
		beschreibung=(beschreibung or "").strip()[:5000],
		neuer_ek=_number(ek, "EK", 100000),
		gewicht=_number(gewicht, "Gewicht", 100000) / 1000 if (gewicht or "").strip() else 0,
		laenge=_number(laenge, "Länge", 500) if (laenge or "").strip() else 0,
		breite=_number(breite, "Breite", 500) if (breite or "").strip() else 0,
		hoehe=_number(hoehe, "Höhe", 500) if (hoehe or "").strip() else 0,
		gueltig_ab=nowdate(),
	)
	for n, content in enumerate(images, 1):
		file = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": f"{name}-{n}.jpg",
				"attached_to_doctype": "Lieferantenmeldung",
				"attached_to_name": name,
				"is_private": 1,
				"content": content,
			}
		)
		file.flags.ignore_permissions = True
		file.insert()
	_notify(name)
	return {"ok": True}


def clean_image(data: bytes) -> bytes:
	"""Foto neu als JPEG speichern: nur echte Bilder, verkleinert, ohne Aufnahmeort und andere Metadaten."""
	from PIL import Image, ImageOps, UnidentifiedImageError

	if len(data) > MAX_BYTES:
		frappe.throw(_("Ein Foto darf höchstens 12 MB groß sein."))
	try:
		image = Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP"))
		if image.width * image.height > 80_000_000:
			frappe.throw(_("Das Foto ist zu groß."))
		image = ImageOps.exif_transpose(image)
		if image.mode in ("RGBA", "LA", "P"):
			image = image.convert("RGBA")
			white = Image.new("RGB", image.size, "white")
			white.paste(image, mask=image.getchannel("A"))
			image = white
		image = image.convert("RGB")
		image.thumbnail((MAX_EDGE, MAX_EDGE))
		out = io.BytesIO()
		image.save(out, "JPEG", quality=88)
	except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
		frappe.throw(_("Bitte nur Fotos als JPG, PNG oder WebP hochladen."))
	return out.getvalue()


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=20, seconds=3600)
def wish(text: str):
	supplier = current_supplier()
	text = (text or "").strip()[:3000]
	if not text:
		frappe.throw(_("Bitte kurz beschreiben, was fehlt."))
	_notify(_report(supplier=supplier, art="Funktionswunsch", titel=text.split("\n")[0][:140], beschreibung=text))
	return {"ok": True}
