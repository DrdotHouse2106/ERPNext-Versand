from __future__ import annotations

import base64
import json
import re
from typing import ClassVar

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, escape_html, flt, get_url_to_form, now_datetime

from versand_integration.carriers import base as cbase
from versand_integration.carriers.base import LabelResult, TrackingNotSupported, TrackingResult
from versand_integration.carriers.exceptions import CarrierError
from versand_integration.carriers.registry import get_carrier

STATUS_DRAFT = "Entwurf"
STATUS_CREATED = "Etikett erstellt"
STATUS_CANCELLED = "Storniert"
STATUS_ERROR = "Fehler"

# Obergrenze fuer die API-Protokollfelder (api_request/api_response). Ohne Limit
# landen z. B. die kompletten Base64-Etiketten einer Mehrpaketsendung im
# Dokument - die haengen als File schon am Dokument und blaehen sonst Tabelle
# und Backups je Sendung um hunderte KB auf.
_MAX_API_LOG_CHARS = 100000

# Felder, die ausschliesslich der Carrier-Pfad (create_label/_apply_label_result)
# befuellen darf. `read_only` im DocType ist nur eine UI-Eigenschaft - per REST
# oder frm.call({doc}) kommen diese Werte sonst ungeprueft vom Client und
# landen ueber on_submit im Lieferschein (z. B. eine javascript:-Tracking-URL
# oder eine erfundene Sendungsnummer ohne Carrier-Auftrag).
_CARRIER_FIELDS = (
	"status",
	"shipment_number",
	"tracking_number",
	"tracking_url",
	"label_file",
	"return_label_file",
	"error_message",
	"api_request",
	"api_response",
)


def _api_log(payload) -> str | None:
	"""Request/Response fuer die API-Protokollfelder serialisieren (gekuerzt)."""
	if payload is None:
		return None
	text = json.dumps(payload, indent=2, ensure_ascii=False, default=str)
	if len(text) <= _MAX_API_LOG_CHARS:
		return text
	# Kuerzung kenntlich machen - sonst sieht der Rest nach kaputtem JSON aus.
	return text[:_MAX_API_LOG_CHARS] + f"\n… gekürzt bei {_MAX_API_LOG_CHARS} Zeichen …"


class Versandsendung(Document):
	# ------------------------------------------------------------- lifecycle
	def validate(self):
		self._protect_carrier_fields()
		self._sync_from_delivery_note()
		if self.carrier_data_optout:
			self.receiver_email = self.receiver_phone = None
		self._split_street()
		self._ensure_weight()
		if not self.status:
			self.status = STATUS_DRAFT

	def before_submit(self):
		if self.status != STATUS_CREATED or not self.shipment_number:
			frappe.throw(
				_("Bitte zuerst über »Etikett erstellen« ein Versandetikett erzeugen.")
			)
		# Das Etikett muss als File an genau diesem Dokument haengen - sonst
		# liesse sich eine Sendung mit per REST gesetztem Status "buchen", ohne
		# dass je ein Carrier-Auftrag stattgefunden hat.
		if not self.label_file or not frappe.db.exists(
			"File",
			{
				"file_url": self.label_file,
				"attached_to_doctype": self.doctype,
				"attached_to_name": self.name,
			},
		):
			frappe.throw(_("Zu dieser Sendung ist kein vom Carrier erzeugtes Etikett hinterlegt."))

	def on_submit(self):
		self._write_back_to_delivery_note()
		self._release_shop_mail()

	def on_cancel(self):
		self.flags.ignore_links = True
		if self.shipment_number and self.status == STATUS_CREATED:
			try:
				self._cancel_with_carrier()
			except CarrierError as exc:
				frappe.throw(
					_("Sendung konnte beim Carrier nicht storniert werden: {0}").format(escape_html(str(exc)))
				)
		# db_set statt einfacher Zuweisung: on_cancel laeuft in Frappes
		# run_post_save_methods(), also NACH dem db_update() des Storno-Saves -
		# ein `self.status = ...` hier landet nie in der Datenbank und die
		# Sendung bliebe dauerhaft auf "Etikett erstellt" stehen.
		self.db_set("status", STATUS_CANCELLED, update_modified=False)
		self._clear_delivery_note_backref()

	# ------------------------------------------------------------- prefill
	def _protect_carrier_fields(self):
		"""Carrier-befuellte Felder gegen Client-Werte absichern.

		Nur der Carrier-Pfad (Flag `from_carrier`) darf sie setzen. Bei neuen
		Dokumenten werden sie auf den Anfangszustand gesetzt, bei bestehenden
		gilt der Stand aus der Datenbank.
		"""
		if self.flags.from_carrier:
			return
		if self.is_new():
			self.status = STATUS_DRAFT
			for field in _CARRIER_FIELDS[1:]:
				self.set(field, None)
			return
		stored = frappe.db.get_value(self.doctype, self.name, list(_CARRIER_FIELDS), as_dict=True)
		if stored:
			for field in _CARRIER_FIELDS:
				self.set(field, stored.get(field))

	def _sync_from_delivery_note(self):
		if not self.delivery_note:
			return
		dn = frappe.get_doc("Delivery Note", self.delivery_note)
		# Wer eine Versandsendung direkt anlegt, darf darueber nicht Kunden- und
		# Adressdaten eines Lieferscheins lesen, den er selbst nicht sehen darf.
		frappe.has_permission("Delivery Note", "read", doc=dn, throw=True)
		self.customer = dn.customer
		self.customer_name = dn.customer_name
		if not self.versandabsender:
			self.versandabsender = dn.get("vi_versandabsender")
		if not self.currency:
			self.currency = dn.currency or "EUR"
		if not self.reference:
			self.reference = dn.po_no or dn.name

		if not self.receiver_name:
			self.receiver_name = dn.customer_name
		if dn.get("ecommerce_carrier_data_optout"):
			self.carrier_data_optout = 1

		address_name = dn.shipping_address_name or dn.customer_address
		if address_name and not (self.receiver_street or self.receiver_postal_code):
			addr = frappe.get_doc("Address", address_name)
			# Ein Titel nur aus Ziffern ist die Kundennummer aus einer Datenübernahme, kein Name
			title = (addr.address_title or "").strip()
			if title and not title.isdigit():
				self.receiver_name = title
			self.receiver_street = self.receiver_street or addr.address_line1
			self.receiver_address_addition = self.receiver_address_addition or addr.address_line2
			self.receiver_postal_code = self.receiver_postal_code or addr.pincode
			self.receiver_city = self.receiver_city or addr.city
			self.receiver_country = self.receiver_country or addr.country
			self.receiver_email = self.receiver_email or addr.email_id
			self.receiver_phone = self.receiver_phone or addr.phone

		if not self.receiver_email and dn.contact_email:
			self.receiver_email = dn.contact_email
		if not self.total_weight and not self.packages:
			self.total_weight = flt(dn.total_net_weight)

	def _split_street(self):
		from versand_integration.carriers.dhl.mapper import split_street

		if self.receiver_street and not self.receiver_house_number:
			street, house = split_street(self.receiver_street)
			if house:
				self.receiver_street = street
				self.receiver_house_number = house

	def _ensure_weight(self):
		if self.carrier == "Deutsche Post":
			return  # Briefe: Gewicht steckt im Produktcode, nicht in der Sendung
		if self.packages:
			total = sum(flt(p.weight_kg) for p in self.packages)
			if total <= 0:
				frappe.throw(_("Jedes Paket benötigt ein Gewicht > 0."))
			self.total_weight = total
		elif flt(self.total_weight) <= 0:
			frappe.throw(
				_("Gesamtgewicht (kg) fehlt. Bitte im Lieferschein pflegen oder hier eintragen.")
			)

	# --------------------------------------------------------------- labels
	@frappe.whitelist()
	def create_label(self):
		self.check_permission("write")
		if self.docstatus != 0:
			frappe.throw(_("Etiketten können nur im Entwurf erstellt werden."))

		if not self.is_new():
			# Zeile bis zum Ende dieser Transaktion sperren und den Status frisch
			# aus der DB lesen - verhindert, dass zwei parallele Aufrufe (Doppel-
			# klick, zwei Tabs) auf eine bereits gespeicherte Sendung beide einen
			# Carrier-Auftrag ausloesen (doppeltes Etikett / doppelte Portokasse-
			# Abbuchung), weil beide noch den alten "Entwurf"-Status im Speicher
			# sehen. Für eine noch nicht gespeicherte Sendung (is_new()) gibt es
			# noch keine DB-Zeile zu sperren - dieser Fall wird unten beim ersten
			# self.save() als normaler Insert behandelt.
			current_status, current_shipment_number = frappe.db.get_value(
				self.doctype, self.name, ["status", "shipment_number"], for_update=True
			)
			if current_status == STATUS_CREATED and current_shipment_number:
				frappe.throw(_("Für diese Sendung existiert bereits ein Etikett ({0}).").format(
					escape_html(current_shipment_number)
				))

		carrier = get_carrier(self.carrier)
		# Ab hier schreibt der Carrier-Pfad die geschuetzten Felder (siehe
		# _protect_carrier_fields) - fuer die folgenden save()-Aufrufe freigeben.
		self.flags.from_carrier = True
		try:
			result: LabelResult = carrier.create_label(self)
		except CarrierError as exc:
			self.status = STATUS_ERROR
			self.error_message = _format_error(exc)
			if getattr(exc, "raw", None):
				self.api_response = _api_log(exc.raw)
			self.save()
			frappe.db.commit()
			frappe.throw(escape_html(self.error_message), title=_("Etikett fehlgeschlagen"))

		self._apply_label_result(result)
		if not carrier.supports_tracking:
			# Automatische Abfrage gibt es (noch) nicht, unabhängig davon ob der
			# Carrier für diese Sendung/Produkt eine Track-ID geliefert hat
			# (z. B. Deutsche Post "Basistracking" bei manchen Brief-/
			# Warensendungs-Produkten) - Polling waere ohnehin wirkungslos.
			self.tracking_polling_active = 0
			if self.tracking_number:
				self.tracking_status_text = _(
					"Track-ID {0} vorhanden (Basistracking) – eine automatische Abfrage ist für "
					"{1} noch nicht implementiert. Status ggf. manuell bei der Post-/DHL-"
					"Sendungsverfolgung prüfen."
				).format(self.tracking_number, self.carrier)
			else:
				self.tracking_status_text = _(
					"Für dieses Produkt wurde keine Track-ID zurückgegeben (kein Tracking)."
				)
		self.save()

		if self._auto_submit_enabled():
			self.submit()
		return {
			"name": self.name,
			"status": self.status,
			"shipment_number": self.shipment_number,
			"tracking_url": self.tracking_url,
			"label_file": self.label_file,
		}

	_SETTINGS_DOCTYPE: ClassVar[dict[str, str]] = {
		"DHL": "DHL Settings",
		"DPD": "DPD Settings",
		"Deutsche Post": "Deutsche Post Settings",
	}

	def _carrier_settings(self):
		return frappe.get_cached_doc(self._SETTINGS_DOCTYPE.get(self.carrier, "DHL Settings"))

	def _auto_submit_enabled(self) -> bool:
		settings = self._carrier_settings()
		if cint(getattr(settings, "validate_only", 0)):
			return False
		# Internetmarke-Vorschau ist keine echte Sendung -> nicht automatisch buchen.
		if self.carrier == "Deutsche Post" and (
			getattr(settings, "mode", "") or ""
		).startswith("Vorschau"):
			return False
		return bool(cint(getattr(settings, "auto_submit", 1)))

	def _apply_label_result(self, result: LabelResult):
		self.status = STATUS_CREATED
		self.error_message = None
		self.shipment_number = result.shipment_number
		self.tracking_number = result.tracking_number
		self.tracking_url = _safe_tracking_url(result.tracking_url)
		self.api_request = _api_log(result.raw_request)
		self.api_response = _api_log(result.raw_response)

		if result.label_b64:
			self.label_file = self._save_label(
				result.label_b64, result.label_mimetype, suffix=result.shipment_number
			)
		if result.return_label_b64:
			self.return_label_file = self._save_label(
				result.return_label_b64,
				result.return_label_mimetype,
				suffix=f"Retoure-{result.shipment_number}",
			)

		for pkg, res_pkg in zip(self.packages or [], result.packages, strict=False):
			pkg.shipment_number = res_pkg.shipment_number
			pkg.tracking_number = res_pkg.tracking_number
			if res_pkg.label_b64:
				pkg.label_file = self._save_label(
					res_pkg.label_b64, res_pkg.label_mimetype, suffix=res_pkg.shipment_number
				)

	def _save_label(self, b64: str, mimetype: str, suffix: str) -> str:
		ext = "pdf" if mimetype == "application/pdf" else "zpl"
		filename = f"{self.carrier}-Label-{suffix or self.name}.{ext}"
		_file = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": filename,
				"attached_to_doctype": self.doctype,
				"attached_to_name": self.name,
				"is_private": 1,
				"content": base64.b64decode(b64),
			}
		)
		_file.flags.ignore_permissions = True
		_file.insert()
		return _file.file_url

	def _cancel_with_carrier(self):
		carrier = get_carrier(self.carrier)
		result = carrier.cancel_label(self)
		# db_set: laeuft aus on_cancel heraus, also nach dem db_update() des
		# Saves - eine einfache Zuweisung waere verloren (siehe on_cancel).
		self.db_set("api_response", _api_log(result), update_modified=False)

	# ---------------------------------------------------------- tracking
	@frappe.whitelist()
	def refresh_tracking(self):
		"""Button »Tracking aktualisieren«. Ohne Parameter, damit `commit`
		nicht ueber /api/method von aussen steuerbar ist."""
		return self._refresh_tracking()

	def _refresh_tracking(self, commit: bool = False):
		self.check_permission("write")
		if not (self.shipment_number or self.tracking_number):
			frappe.throw(_("Für diese Sendung gibt es noch keine Sendungsnummer."))
		try:
			result: TrackingResult = get_carrier(self.carrier).track(self)
		except TrackingNotSupported:
			if self.tracking_polling_active:
				# Selbstheilung fuer Sendungen, die vor diesem Fix erstellt wurden.
				self.tracking_polling_active = 0
				if self.tracking_number:
					self.tracking_status_text = _(
						"Track-ID {0} vorhanden (Basistracking) – eine automatische Abfrage ist "
						"für {1} noch nicht implementiert."
					).format(self.tracking_number, self.carrier)
				else:
					self.tracking_status_text = _(
						"Für dieses Produkt wurde keine Track-ID zurückgegeben (kein Tracking)."
					)
				self.flags.ignore_validate = True
				self.save()
				if commit:
					frappe.db.commit()
			frappe.msgprint(
				_("Für {0} gibt es (noch) keine automatische Sendungsverfolgung.").format(self.carrier)
			)
			return {"status": self.tracking_status}
		except CarrierError as exc:
			frappe.throw(_("Tracking fehlgeschlagen: {0}").format(escape_html(str(exc))))

		changed = self._apply_tracking_result(result)
		self.flags.ignore_validate = True
		self.save()
		self._mirror_tracking_to_delivery_note()
		if changed and result.status in (cbase.TRACK_PROBLEM, cbase.TRACK_RETURN):
			_notify_problem(self)
		if commit:
			frappe.db.commit()
		return {"status": self.tracking_status, "text": self.tracking_status_text}

	def _apply_tracking_result(self, result: TrackingResult) -> bool:
		previous = self.tracking_status

		# Carrier kennen alte Sendungsnummern irgendwann nicht mehr (DHL z. B. nach
		# einigen Wochen) und liefern dann "Unbekannt"/404 – auch für Sendungen, deren
		# letzter bekannter Status längst final war. Ein solches Ergebnis darf einen
		# bereits bekannten Status NIEMALS überschreiben ("wieder offen"), sonst
		# würden alte Sendungen reihenweise auf "Unbekannt" zurückfallen.
		if result.status == cbase.TRACK_UNKNOWN and previous and previous != cbase.TRACK_UNKNOWN:
			self.tracking_data_expired = 1
			self.tracking_polling_active = 0
			self.tracking_last_update = now_datetime()
			return False

		self.tracking_status = result.status or cbase.TRACK_UNKNOWN
		self.tracking_status_text = (result.status_text or "")[:280]
		self.tracking_last_update = result.last_update or now_datetime()
		self.tracking_data_expired = 0
		if result.delivered_on:
			self.tracking_delivered_on = result.delivered_on

		self.set("tracking_events", [])
		for ev in result.events:
			self.append(
				"tracking_events",
				{
					"event_time": ev.event_time,
					"status": ev.status,
					"location": ev.location,
					"description": ev.description,
				},
			)

		if self.tracking_status in cbase.TRACK_FINAL:
			self.tracking_polling_active = 0
		return self.tracking_status != previous

	def _mirror_tracking_to_delivery_note(self):
		if not self.delivery_note:
			return
		if frappe.db.get_value("Delivery Note", self.delivery_note, "vi_versandsendung") != self.name:
			return
		frappe.db.set_value(
			"Delivery Note",
			self.delivery_note,
			{
				"vi_tracking_status": self.tracking_status,
				"vi_tracking_delivered_on": self.tracking_delivered_on,
			},
			update_modified=False,
		)

	# ------------------------------------------------- delivery note backref
	def _write_back_to_delivery_note(self):
		if not self.delivery_note:
			return
		frappe.db.set_value(
			"Delivery Note",
			self.delivery_note,
			{
				"vi_versandsendung": self.name,
				"vi_sendungsnummer": self._trackable_number(),
				"vi_tracking_url": self.tracking_url,
			},
			update_modified=False,
		)

	def _trackable_number(self) -> str | None:
		"""Nummer, mit der der Kunde die Sendung verfolgen kann.

		Die Basis-Sendungsverfolgung der Internetmarke (Nummer der Marke) gibt es laut
		Deutscher Post nur für Briefe und Postkarten, nicht für Warensendung und Dialogpost."""
		if self.carrier == "Deutsche Post" and not self.tracking_number:
			code = self.dp_product_code or frappe.db.get_single_value("Deutsche Post Settings", "default_product_code")
			title = (frappe.db.get_value("Deutsche Post Produkt", code, "title") if code else "") or ""
			if not re.search(r"brief|postkarte", title, re.IGNORECASE):
				return None
		return self.shipment_number

	def _release_shop_mail(self):
		"""Die Versandmail des Shops wartet auf das Etikett: jetzt senden, auch ohne Sendungsnummer
		(nur mit ecommerce_integrations, das auch die Nummer an den Shop meldet)."""
		if self.delivery_note and self.shipment_number and "ecommerce_integrations" in frappe.get_installed_apps():
			frappe.enqueue(
				"ecommerce_integrations.ecommerce_integrations.shipping_mail.release",
				delivery_note=self.delivery_note,
				queue="short",
				enqueue_after_commit=True,
			)

	def _clear_delivery_note_backref(self):
		if not self.delivery_note:
			return
		if frappe.db.get_value("Delivery Note", self.delivery_note, "vi_versandsendung") == self.name:
			frappe.db.set_value(
				"Delivery Note",
				self.delivery_note,
				{"vi_versandsendung": None, "vi_sendungsnummer": None, "vi_tracking_url": None},
				update_modified=False,
			)


def _safe_tracking_url(url: str | None) -> str | None:
	"""Nur https-URLs werden als Tracking-Link uebernommen - alles andere
	(z. B. ein javascript:-Schema) wird verworfen und protokolliert."""
	if not url:
		return None
	if url.lower().startswith("https://"):
		return url
	frappe.log_error(title="Versand: ungültige Tracking-URL verworfen", message=url[:500])
	return None


def _format_error(exc: CarrierError) -> str:
	msg = str(exc)
	details = getattr(exc, "messages", None)
	if details:
		msg += "\n\n" + "\n".join(f"• {d}" for d in details)
	return msg


def _notify_problem(doc):
	"""Desk-Benachrichtigung (und optional E-Mail) bei Zustellproblem/Retoure."""
	try:
		settings = frappe.get_cached_doc("Versand Integration Settings")
	except frappe.DoesNotExistError:
		return
	if not cint(settings.tracking_notify_problems):
		return

	if doc.tracking_problem_notified == doc.tracking_status:
		return

	role = settings.tracking_notify_role or "Stock Manager"
	role_holders = frappe.get_all(
		"Has Role", filters={"role": role, "parenttype": "User"}, pluck="parent"
	)
	if not role_holders:
		return
	# Eine Abfrage statt eines get_value() je Rolleninhaber - bei einer Rolle mit
	# vielen Nutzern lief das sonst als N+1 bei jedem Poll-Durchlauf.
	users = frappe.get_all(
		"User",
		filters={"name": ["in", role_holders], "enabled": 1},
		fields=["name", "email"],
	)
	if not users:
		return

	# tracking_status ist ein fester Select-Wert (sicher); shipment_number und
	# tracking_status_text kommen roh vom Carrier und landen hier in HTML-
	# gerendertem Kontext (Notification Log / E-Mail) - escapen.
	subject = _("Versand: {0} – {1}").format(
		doc.tracking_status, escape_html(doc.shipment_number or doc.name)
	)
	message = _("Sendung {0} ({1}, {2}): {3}").format(
		doc.name,
		doc.carrier,
		escape_html(doc.customer_name or ""),
		escape_html(doc.tracking_status_text or doc.tracking_status),
	)
	for user in users:
		frappe.get_doc(
			{
				"doctype": "Notification Log",
				"subject": subject,
				"email_content": message,
				"for_user": user.name,
				"type": "Alert",
				"document_type": "Versandsendung",
				"document_name": doc.name,
			}
		).insert(ignore_permissions=True)

	if cint(settings.tracking_notify_email):
		recipients = [u.email or u.name for u in users]
		frappe.sendmail(
			recipients=recipients,
			subject=subject,
			message=f"{message}<br><br>{get_url_to_form('Versandsendung', doc.name)}",
			reference_doctype="Versandsendung",
			reference_name=doc.name,
		)

	frappe.db.set_value(
		"Versandsendung", doc.name, "tracking_problem_notified", doc.tracking_status, update_modified=False
	)
