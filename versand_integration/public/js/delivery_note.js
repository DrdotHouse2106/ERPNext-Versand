// Nur Links oeffnen, die vom Carrier bzw. vom Datei-Upload stammen koennen:
// https-URLs und private Dateianhaenge. Ein per REST gesetztes javascript:-
// Schema wuerde sonst im Desk-Origin ausgefuehrt.
function vi_safe_open(url) {
	if (typeof url === "string" && (/^https:\/\//i.test(url) || url.startsWith("/private/files/"))) {
		window.open(url, "_blank");
	} else {
		frappe.show_alert({ message: __("Link wurde nicht geöffnet (unzulässiges Format)."), indicator: "red" });
	}
}

frappe.ui.form.on("Delivery Note", {
	refresh(frm) {
		if (frm.doc.docstatus !== 1) return;

		if (frm.doc.vi_versandsendung) {
			frm.add_custom_button(
				__("Versandsendung öffnen"),
				() => frappe.set_route("Form", "Versandsendung", frm.doc.vi_versandsendung),
				__("Versand")
			);
			if (frm.doc.vi_tracking_url) {
				frm.add_custom_button(
					__("Sendung verfolgen"),
					() => vi_safe_open(frm.doc.vi_tracking_url),
					__("Versand")
				);
			}
		} else {
			frm.add_custom_button(
				__("Versandetikett erstellen"),
				() => choose_carrier_and_create(frm),
				__("Versand")
			);
		}
		add_dropship_button(frm);
		add_dropshipper_buttons(frm);
	},
});

function add_dropship_button(frm) {
	frappe.db.get_single_value("Versand Integration Settings", "strecke_email").then((email) => {
		if (!email) return;
		frm.add_custom_button(__("An Lieferant zum Versand senden"), () => send_to_supplier(frm, email), __("Versand"));
	});
}

// Dropshipper aus der Tabelle in den Settings: Etikett-Vorschlag und »An … senden«
async function add_dropshipper_buttons(frm) {
	const name = frm.doc.name;
	const rows = await frappe.xcall("versand_integration.dropship.get_suppliers", { delivery_note: name });
	if (frm.doc.name !== name) return;
	frm.vi_dropshipper = rows[0] || null;
	for (const r of rows) {
		frm.add_custom_button(__("An {0} senden", [r.name]), () => send_to_dropshipper(frm, r), __("Versand"));
	}
}

function send_to_dropshipper(frm, r) {
	if (r.carrier && !frm.doc.vi_versandsendung) {
		frappe.msgprint(__("Bitte zuerst »Versandetikett erstellen«, das Etikett geht mit an {0}.", [frappe.utils.escape_html(r.name)]));
		return;
	}
	const d = new frappe.ui.Dialog({
		title: __("An {0} senden", [r.name]),
		fields: [
			{ fieldname: "info", fieldtype: "HTML", options: `<p>${r.telegram ? __("Lieferschein und Etikett per E-Mail und Telegram.") : __("Lieferschein und Etikett per E-Mail.")}</p>` },
			{ fieldname: "note", fieldtype: "Small Text", label: __("Hinweis an den Dropshipper") },
			{ fieldname: "allow_unpaid", fieldtype: "Check", label: __("Auch senden, wenn der Shop-Auftrag noch nicht bezahlt ist") },
		],
		primary_action_label: __("Senden"),
		async primary_action(v) {
			d.hide();
			await frappe.xcall("versand_integration.dropship.send", {
				delivery_note: frm.doc.name, supplier: r.supplier, note: v.note || null, allow_unpaid: v.allow_unpaid || 0,
			});
			frappe.show_alert({ message: __("An {0} gesendet", [r.name]), indicator: "green" });
			frm.reload_doc();
		},
	});
	d.show();
}

async function send_to_supplier(frm, email) {
	const addr = frm.doc.shipping_address_name || frm.doc.customer_address;
	const country = addr ? (await frappe.db.get_value("Address", addr, "country")).message?.country : null;
	const d = new frappe.ui.Dialog({
		title: __("An Lieferant zum Versand senden"),
		fields: [
			{
				fieldname: "info",
				fieldtype: "HTML",
				options: `<p>${__("E-Mail mit Lieferschein an {0}.", [frappe.utils.escape_html(email)])}</p>`,
			},
			{
				fieldname: "own_label",
				fieldtype: "Check",
				label: __("Eigenes Versandetikett erstellen und mitschicken"),
				default: country && country !== "Germany" ? 1 : 0,
				description: __("Vorbelegt bei Lieferung ins Ausland (Lieferland: {0}).", [frappe.utils.escape_html(country || "?")]),
			},
			{ fieldname: "note", fieldtype: "Small Text", label: __("Zusätzlicher Hinweis an den Lieferanten") },
			{ fieldname: "allow_unpaid", fieldtype: "Check", label: __("Auch senden, wenn der Shop-Auftrag noch nicht bezahlt ist") },
		],
		primary_action_label: __("Senden"),
		primary_action(values) {
			d.hide();
			frappe.call({
				method: "versand_integration.api.send_to_dropship_supplier",
				args: { delivery_note: frm.doc.name, own_label: values.own_label, note: values.note || null, allow_unpaid: values.allow_unpaid },
				freeze: true,
				freeze_message: __("Wird gesendet …"),
				callback: (r) => {
					if (r.exc) return;
					frappe.show_alert({ message: __("An Lieferant gesendet"), indicator: "green" });
					frm.reload_doc();
				},
			});
		},
	});
	d.show();
}

// Vorschlag aus der Versandart des Auftrags, z. B. »DPD Paket«, »DHL Kleinpaket«, »Warenpost«
function suggest_shipping(frm, country) {
	const method = (frm.doc.shopware_shipping_method || "").toLowerCase();
	const abroad = country && country !== "Germany";
	if (method.includes("dpd")) return { carrier: "DPD" };
	if (!abroad && /warenpost|warensendung|brief/.test(method)) return { carrier: "Deutsche Post" };
	if (abroad) return { carrier: "DHL", product: "DHL Paket International" };
	if (method.includes("kleinpaket")) return { carrier: "DHL", product: "DHL Kleinpaket (national)" };
	if (method.includes("dhl")) return { carrier: "DHL", product: "DHL Paket (national)" };
	return { carrier: "DHL" };
}

async function choose_carrier_and_create(frm) {
	const addr = frm.doc.shipping_address_name || frm.doc.customer_address;
	const [opts, country] = await Promise.all([
		frappe.xcall("versand_integration.api.get_label_options"),
		addr ? frappe.db.get_value("Address", addr, "country").then((r) => r.message?.country) : null,
	]);
	const ds = frm.vi_dropshipper;
	const suggestion = ds?.carrier ? { carrier: ds.carrier, product: ds.product } : suggest_shipping(frm, country);

	const d = new frappe.ui.Dialog({
		title: __("Versandetikett erstellen"),
		fields: [
			{
				fieldname: "carrier",
				label: __("Carrier"),
				fieldtype: "Select",
				options: ["DHL", "DPD", "Deutsche Post"],
				default: suggestion.carrier,
				reqd: 1,
				description: frm.doc.shopware_shipping_method
					? __("Versandart im Auftrag: {0}", [frappe.utils.escape_html(frm.doc.shopware_shipping_method)])
					: "",
				onchange: () => set_products(),
			},
			{ fieldname: "product", label: __("Produkt"), fieldtype: "Select", reqd: 1, onchange: () => toggle_gogreen() },
			{
				fieldname: "weight",
				label: __("Gewicht (kg)"),
				fieldtype: "Float",
				precision: 3,
				default: frm.doc.total_net_weight || ds?.weight || "",
				depends_on: "eval:doc.carrier != 'Deutsche Post'",
				mandatory_depends_on: "eval:doc.carrier != 'Deutsche Post'",
				description: __("Mit Verpackung."),
			},
			{
				fieldname: "gogreen_plus",
				label: __("GoGreen Plus"),
				fieldtype: "Check",
				depends_on: "eval:doc.carrier == 'DHL'",
				description: __("Anhaken, wenn DHL es laut Vertrag automatisch dazubucht, sonst kommt eine Warnung."),
			},
			{
				fieldname: "print_label",
				label: __("Etikett direkt drucken"),
				fieldtype: "Check",
				default: opts.printer && !ds ? 1 : 0, // beim Dropshipper druckt der Lieferant
				hidden: opts.printer ? 0 : 1,
				description: opts.printer ? __("Drucker: {0}", [frappe.utils.escape_html(opts.printer)]) : "",
			},
			{
				fieldname: "versandabsender",
				label: __("Versandabsender / Marke"),
				fieldtype: "Link",
				options: "Versandabsender",
				default: frm.doc.vi_versandabsender || "",
				description: __("Leer = Standard-Absender."),
			},
			{
				fieldname: "hint",
				fieldtype: "HTML",
				options: `<p class="text-muted small">${__("Mit »Kaufen« wird das Etikett sofort kostenpflichtig erstellt.")}</p>`,
			},
		],
		primary_action_label: __("Kaufen"),
		primary_action(values) {
			d.hide();
			frappe.call({
				method: "versand_integration.api.create_shipment_from_delivery_note",
				args: {
					delivery_note: frm.doc.name,
					create_label: 1,
					carrier: values.carrier,
					versandabsender: values.versandabsender || null,
					product: values.product,
					weight: values.weight || null,
					gogreen_plus: values.gogreen_plus || 0,
					print_label: values.print_label || 0,
				},
				freeze: true,
				freeze_message: __("Versandetikett wird bei {0} erstellt …", [values.carrier]),
				callback: (r) => {
					if (r.exc || !r.message) return;
					const res = r.message;
					// shipment_number kommt vom Carrier (roh) - vor dem HTML-Rendering escapen.
					const shipment_number = res.shipment_number
						? frappe.utils.escape_html(res.shipment_number)
						: res.status;
					frappe.show_alert({
						message: __("Versandsendung {0} – {1}", [res.name, shipment_number]),
						indicator: res.status === "Etikett erstellt" ? "green" : "orange",
					});
					frm.reload_doc();
					if (res.label_file) {
						if (!values.print_label) vi_safe_open(res.label_file);
					} else frappe.set_route("Form", "Versandsendung", res.name);
				},
			});
		},
	});

	function toggle_gogreen() {
		d.set_value("gogreen_plus", d.get_value("product") === "DHL Paket (national)" ? 1 : 0);
	}
	function set_products() {
		const carrier = d.get_value("carrier");
		const list = opts[carrier] || [];
		d.set_df_property("product", "options", list);
		const wanted = (carrier === suggestion.carrier && suggestion.product) || opts.defaults[carrier];
		d.set_value("product", list.some((o) => o.value === wanted) ? wanted : list[0]?.value).then(toggle_gogreen);
	}
	d.show();
	set_products();
}
